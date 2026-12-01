from fastapi import APIRouter, Depends

from src.routes.dependencies import analyst, current_account
from src.schemas.requests import CalibrationRequest
from src.services import calibrations

router = APIRouter(dependencies=[Depends(current_account)])
LOOMS = ("ZS-1", "ZS-2", "ZS-3")


@router.get("/calibrations", summary="织台校表数据")
def list_calibrations():
    return calibrations.list_calibrations()


@router.put("/calibrations/{loom}", status_code=200, summary="录入/更新织台校表")
def update_calibration(loom: str, body: CalibrationRequest, account=Depends(analyst)):
    if loom not in LOOMS:
        from fastapi import HTTPException
        raise HTTPException(422, f"织台应为 {' / '.join(LOOMS)}。")
    item, invalidated = calibrations.update_calibration(loom, body, account.email)
    return {"calibration": item, "invalidated_run_ids": invalidated}
