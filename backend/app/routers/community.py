"""Public community figure for the homepage counter (see app/community.py)."""
from fastapi import APIRouter, BackgroundTasks

from .. import community

router = APIRouter(prefix="/community", tags=["community"])


@router.get("")
def community_count(background: BackgroundTasks):
    if community.claim_refresh():
        background.add_task(community.refresh)
    return community.get()
