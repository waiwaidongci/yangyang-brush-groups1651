"""卡尺校准改判评估。

在已批准的分组模型上评估测量偏差：同一把卡尺测量的刷束共用一对
（长度、束径）偏差，各自在校准范围内取值；根数与类别照旧，距离打平留原组。
按组报告最多可同时改判的束数，以及达到它的各卡尺偏差与刷束编号。

偏差 (u, v) 以标准化单位计入露毛长度与束径两列。束 i 从本组 own 改判到
备选组 alt 的距离差对 (u, v) 是线性的：Δd = α·u + β·v + γ0，改判条件是
存在某个 alt 使 Δd < 0（严格小于，打平留原组）。因此每束的改判区域是
偏差矩形内若干开半平面的并，按卡尺分解后可精确求解最大同时改判数。
"""
import hashlib
import json
from dataclasses import dataclass
from math import hypot

from .clustering import MixedData, fit, mismatches
from .diagnostics import display_group_codes
from .project import parameters
from .schema import CALIBRATION_TOLERANCES, normalize_rows, text_cell


FORMULA_VERSION = 'cal-1'
MAX_CALIPER_LINES = 1500
CURRENT = 'current'
STALE = 'stale'


@dataclass(frozen=True)
class Model:
    """按出具时的台账与运行参数重建的已批准分组模型。"""

    rows: list
    config: dict
    data: MixedData
    trial: object
    codes: dict


def build_model(rows, settings):
    rows = sorted(normalize_rows(rows), key=lambda row: row['id'])
    config = parameters(settings)
    data = MixedData.from_rows(rows)
    trial, _ = fit(data, config['groups'], config['category_weight'], config['starts'])
    return Model(rows, config, data, trial, display_group_codes(rows, trial))


def model_fingerprint(rows, settings):
    canonical = json.dumps({'rows': rows, 'settings': settings},
                           ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_rule(payload, bundle_ids):
    if not isinstance(payload, dict) or set(payload) != {'length_tolerance_mm', 'diameter_tolerance_mm', 'calipers'}:
        raise ValueError('校准规则须包含长度偏差范围、束径偏差范围和卡尺分配')
    rule = {}
    for key, (label, minimum, maximum) in CALIBRATION_TOLERANCES.items():
        value = payload[key]
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            raise ValueError(f'{label}须在 {minimum:g}–{maximum:g} 之间')
        rule[key] = float(value)
    calipers = payload['calipers']
    if not isinstance(calipers, dict) or not calipers:
        raise ValueError('卡尺分配须为卡尺编号到刷束编号列表的映射，且至少一把卡尺')
    wanted = set(bundle_ids)
    seen = set()
    normalized = {}
    for caliper, members in calipers.items():
        try:
            caliper_id = text_cell(caliper, 64)
        except ValueError as error:
            raise ValueError(f'卡尺编号：{error}') from None
        if caliper_id in normalized:
            raise ValueError(f'卡尺编号重复：{caliper_id}')
        if not isinstance(members, list) or not members:
            raise ValueError(f'卡尺 {caliper_id} 须至少测量一束刷束')
        measured = []
        for member in members:
            try:
                bundle = text_cell(member, 64)
            except ValueError as error:
                raise ValueError(f'卡尺 {caliper_id} 的刷束编号：{error}') from None
            if bundle not in wanted:
                raise ValueError(f'卡尺 {caliper_id} 分配的刷束 {bundle} 不在台账中')
            if bundle in seen:
                raise ValueError(f'刷束 {bundle} 被多把卡尺重复分配')
            seen.add(bundle)
            measured.append(bundle)
        normalized[caliper_id] = sorted(measured)
    missing = sorted(wanted - seen)
    if missing:
        raise ValueError('下列刷束未分配卡尺：' + '、'.join(missing[:5]) + (' 等' if len(missing) > 5 else ''))
    rule['calipers'] = {caliper_id: normalized[caliper_id] for caliper_id in sorted(normalized)}
    return rule


def flip_lines(point, centers, own, weight):
    """束 point 相对各备选组的改判半平面 α·u + β·v + γ0 < 0。"""
    a, b, e = point.numeric
    own_center = centers[own]
    o_length, o_diameter, o_count = own_center.numeric
    lines = []
    for alt, center in enumerate(centers):
        if alt == own:
            continue
        c_length, c_diameter, c_count = center.numeric
        alpha = 2.0 * (o_length - c_length)
        beta = 2.0 * (o_diameter - c_diameter)
        gamma0 = ((o_length - c_length) * (2.0 * a - c_length - o_length)
                  + (o_diameter - c_diameter) * (2.0 * b - c_diameter - o_diameter)
                  + (e - c_count) ** 2 - (e - o_count) ** 2
                  + weight * (mismatches(point, center) - mismatches(point, own_center)))
        lines.append((alpha, beta, gamma0, alt))
    return lines


def evaluate(bundle_lines, u, v):
    """偏差 (u, v) 下改判的束：存在备选组使距离差严格为负，打平留原组。"""
    flipped = []
    for index, lines in enumerate(bundle_lines):
        best_alt, best_value = None, 0.0
        for alpha, beta, gamma0, alt in lines:
            value = alpha * u + beta * v + gamma0
            if value < best_value:
                best_value, best_alt = value, alt
        if best_alt is not None:
            flipped.append((index, best_alt))
    return flipped


def _clip(value, limit):
    return max(-limit, min(limit, value))


def _epsilon(point, lines, u_max, v_max):
    scale = max(1.0, u_max, v_max)
    gap = 0.05 * scale
    u, v = point
    for alpha, beta, gamma0 in lines:
        norm = hypot(alpha, beta)
        if not norm:
            continue
        dist = abs(alpha * u + beta * v + gamma0) / norm
        if dist > 1e-9 * scale:
            gap = min(gap, 0.2 * dist)
    for dist in (u_max - u, u + u_max, v_max - v, v + v_max):
        if dist > 1e-9 * scale:
            gap = min(gap, 0.2 * dist)
    return max(gap, 1e-9 * scale)


def _candidates(lines, u_max, v_max):
    """候选证例点：矩形角点、中心、半平面交点及其四邻扰动点。"""
    bases = {(0.0, 0.0), (u_max, v_max), (-u_max, v_max), (u_max, -v_max), (-u_max, -v_max)}
    for first in range(len(lines)):
        a1, b1, c1 = lines[first]
        for second in range(first + 1, len(lines)):
            a2, b2, c2 = lines[second]
            det = a1 * b2 - a2 * b1
            if det == 0.0:
                continue
            u = (b1 * c2 - b2 * c1) / det
            v = (a2 * c1 - a1 * c2) / det
            if abs(u) <= u_max * (1.0 + 1e-9) and abs(v) <= v_max * (1.0 + 1e-9):
                bases.add((_clip(u, u_max), _clip(v, v_max)))
    for alpha, beta, gamma0 in lines:
        if beta != 0.0:
            for u_edge in (u_max, -u_max):
                v = -(gamma0 + alpha * u_edge) / beta
                if abs(v) <= v_max * (1.0 + 1e-9):
                    bases.add((u_edge, _clip(v, v_max)))
        if alpha != 0.0:
            for v_edge in (v_max, -v_max):
                u = -(gamma0 + beta * v_edge) / alpha
                if abs(u) <= u_max * (1.0 + 1e-9):
                    bases.add((_clip(u, u_max), v_edge))
    points = set(bases)
    for base in bases:
        eps = _epsilon(base, lines, u_max, v_max)
        for du in (eps, -eps):
            for dv in (eps, -eps):
                points.add((_clip(base[0] + du, u_max), _clip(base[1] + dv, v_max)))
    return points


def max_flips(bundle_lines, u_max, v_max):
    """单把卡尺在偏差矩形内最多可同时改判的束数及一个证例点。"""
    lines = [line[:3] for lines_for_bundle in bundle_lines for line in lines_for_bundle]
    if len(lines) > MAX_CALIPER_LINES:
        raise ValueError(f'单把卡尺在组内关联 {len(lines)} 个改判半平面，'
                         f'超出精确求解上限 {MAX_CALIPER_LINES}，请拆分卡尺后重试')
    best_key, best = None, (0, 0.0, 0.0, ())
    for u, v in _candidates(lines, u_max, v_max):
        flipped = evaluate(bundle_lines, u, v)
        key = (len(flipped), -(abs(u) + abs(v)), -abs(u), -abs(v), u, v)
        if best_key is None or key > best_key:
            best_key, best = key, (len(flipped), u, v, tuple(flipped))
    return best


def assess_group(model, rule, group_index):
    """单组结论：最多同时改判束数、达到它的各卡尺偏差（mm）与改判刷束。"""
    labels = model.trial.labels
    caliper_of = {bundle: caliper for caliper, bundles in rule['calipers'].items() for bundle in bundles}
    by_caliper = {}
    for index, label in enumerate(labels):
        if label == group_index:
            by_caliper.setdefault(caliper_of[model.rows[index]['id']], []).append(index)
    scale_length, scale_diameter, _ = model.data.scale
    u_max = rule['length_tolerance_mm'] / scale_length if scale_length else 0.0
    v_max = rule['diameter_tolerance_mm'] / scale_diameter if scale_diameter else 0.0
    weight = model.config['category_weight']
    chosen, rejudged = {}, []
    for caliper in sorted(by_caliper):
        indices = sorted(by_caliper[caliper], key=lambda index: model.rows[index]['id'])
        bundle_lines = [flip_lines(model.data.points[index], model.trial.centers, group_index, weight)
                        for index in indices]
        count, u, v, flipped = max_flips(bundle_lines, u_max, v_max)
        chosen[caliper] = (u, v)
        rejudged += [{'id': model.rows[indices[local]]['id'], 'caliper': caliper,
                      'from': model.codes[group_index], 'to': model.codes[alt]}
                     for local, alt in flipped]
    rejudged.sort(key=lambda item: item['id'])
    collateral = []
    for index, label in enumerate(labels):
        if label == group_index:
            continue
        caliper = caliper_of[model.rows[index]['id']]
        u, v = chosen.get(caliper, (0.0, 0.0))
        lines = flip_lines(model.data.points[index], model.trial.centers, label, weight)
        flipped = evaluate([lines], u, v)
        if flipped:
            collateral.append({'id': model.rows[index]['id'], 'caliper': caliper,
                               'from': model.codes[label], 'to': model.codes[flipped[0][1]]})
    members = sum(len(indices) for indices in by_caliper.values())
    deviations = {caliper: {'length_delta_mm': u * scale_length, 'diameter_delta_mm': v * scale_diameter}
                  for caliper, (u, v) in sorted(chosen.items())}
    return {
        'group': model.codes[group_index],
        'members': members,
        'max_rejudge': len(rejudged),
        'stable_members': members - len(rejudged),
        'tolerances': {'length_tolerance_mm': rule['length_tolerance_mm'],
                       'diameter_tolerance_mm': rule['diameter_tolerance_mm']},
        'witness': {'deviations': deviations, 'rejudged': rejudged, 'collateral': collateral},
    }


def assess_run(model, rule):
    return [assess_group(model, rule, group) for group in sorted(model.codes, key=model.codes.get)]


def affected_groups(previous, current, model):
    """规则更新后受影响的组：容差变化影响全部组，否则仅卡尺变动刷束所在组。"""
    if previous is None or any(previous[key] != current[key] for key in CALIBRATION_TOLERANCES):
        return sorted(model.codes)
    before = {bundle: caliper for caliper, bundles in previous['calipers'].items() for bundle in bundles}
    after = {bundle: caliper for caliper, bundles in current['calipers'].items() for bundle in bundles}
    moved = {bundle for bundle in after if before.get(bundle) != after[bundle]}
    return sorted({model.trial.labels[index] for index, row in enumerate(model.rows) if row['id'] in moved})
