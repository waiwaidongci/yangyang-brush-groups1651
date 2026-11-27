from fastapi import APIRouter

from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.calibration import CalibrationRuleCreate
from src.services import calibration

router = APIRouter(prefix='/runs/{run_id}/calibration')


@router.post('/rules', status_code=201)
def create_rule(run_id: int, payload: CalibrationRuleCreate, session: Db, actor: Writer):
    return calibration.create_rule(session, run_id, payload.model_dump(), actor)


@router.get('')
def current(run_id: int, session: Db, actor: Actor):
    return calibration.current(session, run_id, actor)


@router.get('/history')
def history(run_id: int, session: Db, actor: Actor):
    return calibration.history(session, run_id, actor)


@router.get('/conclusions/{conclusion_id}')
def conclusion_detail(run_id: int, conclusion_id: int, session: Db, actor: Actor):
    return calibration.conclusion_detail(session, run_id, conclusion_id, actor)


@router.post('/conclusions/{conclusion_id}/reproduce')
def reproduce(run_id: int, conclusion_id: int, session: Db, actor: Actor):
    return calibration.reproduce(session, run_id, conclusion_id, actor)
