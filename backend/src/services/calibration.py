from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.constants.workflow import Decision, RunStatus
from src.domain.calibration import (CURRENT, FORMULA_VERSION, STALE, affected_groups, assess_group,
                                    build_model, model_fingerprint, validate_rule)
from src.models.calibration import CalibrationConclusion, CalibrationRule
from src.models.review import Review
from src.models.run import Run
from src.services.catalog import get_dataset
from src.services.runs import get_run
from src.utils.time import utc_stamp


def conclusion_info(conclusion, full=False):
    info = {'id': conclusion.id, 'run_id': conclusion.run_id, 'group': conclusion.group_code,
            'rule_version': conclusion.rule_version, 'status': conclusion.status,
            'created_at': conclusion.created_at, 'max_rejudge': conclusion.result['max_rejudge']}
    if full:
        info.update({'snapshot': conclusion.snapshot, 'result': conclusion.result})
    return info


def latest_version(session, run_id):
    statement = select(func.max(CalibrationRule.version)).where(CalibrationRule.run_id == run_id)
    return session.scalar(statement) or 0


def get_conclusion(session, run_id, conclusion_id):
    conclusion = session.get(CalibrationConclusion, conclusion_id)
    if conclusion is None or conclusion.run_id != run_id:
        raise LookupError('找不到校准结论')
    return conclusion


def create_rule(session, run_id, payload, actor):
    run = session.get(Run, run_id)
    if run is None:
        raise LookupError('找不到运行')
    review = session.get(Review, run_id)
    if run.status != RunStatus.COMPLETED or review is None or review.decision != Decision.APPROVED:
        raise HTTPException(409, '仅已批准交接的运行可建立校准规则')
    dataset = get_dataset(session, run.dataset_id)
    rule = validate_rule(payload, [row['id'] for row in dataset.rows])
    model = build_model(dataset.rows, run.settings)
    version = latest_version(session, run_id) + 1
    previous = session.scalar(select(CalibrationRule).where(
        CalibrationRule.run_id == run_id, CalibrationRule.version == version - 1))
    record = CalibrationRule(run_id=run_id, version=version, payload=rule,
                             created_by=actor.id, created_at=utc_stamp())
    session.add(record)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, '校准规则并发更新冲突，请刷新后重试') from None
    affected = affected_groups(previous.payload if previous else None, rule, model)
    affected_codes = {model.codes[group] for group in affected}
    current_conclusions = session.scalars(select(CalibrationConclusion).where(
        CalibrationConclusion.run_id == run_id, CalibrationConclusion.status == CURRENT))
    for conclusion in current_conclusions:
        if conclusion.group_code in affected_codes:
            conclusion.status = STALE
    conclusions = []
    for group in sorted(affected, key=model.codes.get):
        result = assess_group(model, rule, group)
        snapshot = {'formula': FORMULA_VERSION, 'dataset_id': dataset.id,
                    'dataset_checksum': dataset.checksum, 'rows': model.rows,
                    'settings': run.settings, 'rule_version': version, 'rule': rule,
                    'group_index': group, 'model_fingerprint': model_fingerprint(model.rows, run.settings)}
        session.add(CalibrationConclusion(
            run_id=run_id, group_code=model.codes[group], rule_version=version, status=CURRENT,
            snapshot=snapshot, result=result, created_by=actor.id, created_at=utc_stamp()))
        conclusions.append(result)
    session.commit()
    return {'run_id': run_id, 'version': version, 'rule': rule,
            'affected_groups': sorted(affected_codes), 'conclusions': conclusions}


def current(session, run_id, actor):
    get_run(session, run_id, actor)
    statement = select(CalibrationConclusion).where(
        CalibrationConclusion.run_id == run_id,
        CalibrationConclusion.status == CURRENT).order_by(CalibrationConclusion.group_code)
    return {'run_id': run_id, 'latest_rule_version': latest_version(session, run_id),
            'conclusions': [{**conclusion_info(item), 'result': item.result}
                            for item in session.scalars(statement)]}


def history(session, run_id, actor):
    get_run(session, run_id, actor)
    rules = session.scalars(select(CalibrationRule).where(
        CalibrationRule.run_id == run_id).order_by(CalibrationRule.version))
    conclusions = session.scalars(select(CalibrationConclusion).where(
        CalibrationConclusion.run_id == run_id).order_by(CalibrationConclusion.id))
    return {'run_id': run_id,
            'rules': [{'version': rule.version, 'rule': rule.payload, 'created_at': rule.created_at}
                      for rule in rules],
            'conclusions': [conclusion_info(item) for item in conclusions]}


def conclusion_detail(session, run_id, conclusion_id, actor):
    get_run(session, run_id, actor)
    return conclusion_info(get_conclusion(session, run_id, conclusion_id), full=True)


def reproduce(session, run_id, conclusion_id, actor):
    get_run(session, run_id, actor)
    conclusion = get_conclusion(session, run_id, conclusion_id)
    snapshot = conclusion.snapshot
    checked_at = utc_stamp()
    answer = {'conclusion_id': conclusion_id, 'checked_at': checked_at}
    if snapshot['formula'] != FORMULA_VERSION:
        return {**answer, 'reproduced': False,
                'reason': f"出具口径 {snapshot['formula']} 与当前口径 {FORMULA_VERSION} 不同，旧结论按出具时记录保留"}
    model = build_model(snapshot['rows'], snapshot['settings'])
    if model_fingerprint(model.rows, snapshot['settings']) != snapshot['model_fingerprint']:
        return {**answer, 'reproduced': False, 'reason': '出具时的台账或运行参数与记录不符'}
    result = assess_group(model, snapshot['rule'], snapshot['group_index'])
    if result != conclusion.result:
        return {**answer, 'reproduced': False, 'reason': '按出具时记录重算的结果与旧结论不一致'}
    return {**answer, 'reproduced': True, 'reason': None}
