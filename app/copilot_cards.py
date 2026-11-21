"""Result cards: what a Copilot Function shows the Advisor beside the Answer (advisor-copilot spec: Tools, API).

A card holds the engine's figures exactly as the screen it links to serves them, so the two always agree. Cards go to the
user only. The model reads the tool's own PII-free result, never a card.
"""

from typing import Literal

from pydantic import BaseModel

from app.routers.analysis import Queue, QueueRow


class AttentionCard(BaseModel):
    """Who needs attention now: the top rows of the current Analysis Run's Queue, as the Queue endpoint serves them."""

    kind: Literal["who_needs_attention"] = "who_needs_attention"
    run_id: int
    as_of: str | None
    total_clients: int  # on the whole Queue, of which `rows` are the top
    rows: list[QueueRow]  # in Queue order, by priority score
    link: str = "/queue"  # "Open full Queue"


ResultCard = AttentionCard  # one kind so far; later Copilot Functions add theirs as a tagged union on `kind`


def attention_card(queue: Queue, top: int) -> AttentionCard:
    """The card of `queue`'s first `top` rows. `queue` is from a completed Analysis Run (its `run_id` is set)."""
    if queue.run_id is None:
        raise ValueError("no Analysis Run has completed, so there is no Queue to show")
    return AttentionCard(run_id=queue.run_id, as_of=queue.as_of, total_clients=len(queue.items), rows=queue.items[:top])
