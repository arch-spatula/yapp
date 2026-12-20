"""레인지 표에서 진행한 핸드 리뷰를 저장한다: records/reviews/<id>.json 하나가 리뷰 하나다(개인 기록이라 git에 올리지 않는다).

리뷰는 페이지 상태(state: 액션 줄·보드·핸드·스택·읽음·게임 등, 페이지가 정한 모양 그대로)와
제목·메모·싱킹 프로세스·AI 리뷰(글), 생성·수정 시각을 담는다.
"""

import json
import re
from datetime import datetime
from pathlib import Path

REVIEWS = Path("records") / "reviews"
TEXTS = ("title", "memo", "thinking", "ai_review")
ID = re.compile(r"^\d{8}-\d{6}-\d{6}$")  # 생성 시각(마이크로초까지): 파일 이름으로 쓰므로 이 모양만 받는다


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def path_of(review_id: str, folder: Path | None = None) -> Path | None:
    return (folder or REVIEWS) / f"{review_id}.json" if ID.match(review_id or "") else None


def save(data: dict, folder: Path | None = None) -> dict:
    """data에 id가 있고 그 파일이 있으면 덮어쓰고(생성 시각은 그대로), 없으면 새로 만든다. 저장한 리뷰를 돌려준다."""
    folder = folder or REVIEWS
    folder.mkdir(parents=True, exist_ok=True)
    old = load(data.get("id", ""), folder)
    stamp = now()
    review = {
        "id": old["id"] if old else datetime.now().strftime("%Y%m%d-%H%M%S-%f"),
        "created": old["created"] if old else stamp,
        "updated": stamp,
        **{k: str(data.get(k, "")) for k in TEXTS},
        "state": data.get("state") if isinstance(data.get("state"), dict) else {},
    }
    path_of(review["id"], folder).write_text(json.dumps(review, ensure_ascii=False, indent=1))
    return review


def load(review_id: str, folder: Path | None = None) -> dict | None:
    path = path_of(review_id, folder)
    return json.loads(path.read_text()) if path and path.exists() else None


def listing(folder: Path | None = None) -> list[dict]:
    """최근 수정한 것부터: id, 제목, 생성·수정 시각."""
    folder = folder or REVIEWS
    items = []
    for path in folder.glob("*.json") if folder.exists() else []:
        review = json.loads(path.read_text())
        items.append({k: review.get(k, "") for k in ("id", "title", "created", "updated")})
    return sorted(items, key=lambda r: (r["updated"], r["id"]), reverse=True)  # 같은 초면 나중에 만든 것부터


def delete(review_id: str, folder: Path | None = None) -> bool:
    path = path_of(review_id, folder)
    if path and path.exists():
        path.unlink()
        return True
    return False
