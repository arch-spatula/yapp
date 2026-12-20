"""터미널에서 사람이 한 좌석을 맡는 플레이어."""

from pokerkit import (
    AntePosting,
    BlindOrStraddlePosting,
    BoardDealing,
    CheckingOrCalling,
    ChipsPushing,
    CompletionBettingOrRaisingTo,
    Folding,
    HoleCardsShowingOrMucking,
    State,
)

from simulations.hand import CHIP_UNIT

SUITS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
HELP = "f=폴드  c=체크/콜  r 금액=그 금액까지 베팅/레이즈  a=올인"


def cards_text(cards) -> str:
    return " ".join(repr(c)[0] + SUITS[repr(c)[1]] for c in cards)


MIDDLE_POSITIONS = {
    1: ["CO"],
    2: ["HJ", "CO"],
    3: ["UTG", "HJ", "CO"],
    4: ["UTG", "LJ", "HJ", "CO"],
    5: ["UTG", "UTG+1", "LJ", "HJ", "CO"],
    6: ["UTG", "UTG+1", "UTG+2", "LJ", "HJ", "CO"],
}


def position(index: int, count: int) -> str:
    """포지션 순서(SB, BB, ..., 버튼)의 index를 이름으로 바꾼다."""
    if count == 2:
        return ("BB", "BTN/SB")[index]
    if index in (0, 1):
        return ("SB", "BB")[index]
    if index == count - 1:
        return "BTN"
    return MIDDLE_POSITIONS[count - 3][index - 2]


class HumanPlayer:
    def __init__(self, name: str, ask=input, say=print):
        self.name = name
        self.ask = ask
        self.say = say

    def hand_start(self, names: list[str], state: State) -> None:
        self.names = names
        self.seen = 0
        sb, bb = state.blinds_or_straddles[:2]
        ante = max(state.antes)
        self.say(f"\n── 새 판 · 블라인드 {sb}/{bb}" + (f" · BB 앤티 {ante}" if ante else ""))
        for i, (n, stack) in enumerate(zip(names, state.starting_stacks)):
            me = "  ← 나" if n == self.name else ""
            self.say(f"  {position(i, len(names)):7} {n:12} {stack:>9}{me}")

    def hand_over(self, state: State) -> None:
        self._show_new_operations(state)
        me = self.names.index(self.name)
        self.say(f"  판 종료 · 내 스택 {state.stacks[me]}")

    def wants_reentry(self) -> bool:
        return self._yes("칩을 모두 잃었습니다. 리엔트리할까요? [y/n] ")

    def wants_addon(self) -> bool:
        return self._yes("애드온을 받을까요? [y/n] ")

    def act(self, state: State) -> None:
        self._show_turn(state)
        while True:
            words = self.ask(f"  [{HELP}] > ").strip().lower().split()
            try:
                if self._apply(state, words):
                    return
            except ValueError as error:
                self.say(f"  할 수 없는 액션입니다: {error}")
                continue
            self.say("  입력을 다시 확인해 주세요.")

    def _show_turn(self, state: State) -> None:
        self._show_new_operations(state)
        me = state.actor_index
        to_call = state.checking_or_calling_amount
        board = cards_text(state.get_board_cards(0)) or "-"
        self.say(f"  내 카드 {cards_text(state.hole_cards[me])} · 보드 {board}")
        info = f"  팟 {state.total_pot_amount} · 내 스택 {state.stacks[me]} · "
        info += f"콜 {to_call}" if to_call else "체크 가능"
        if state.can_complete_bet_or_raise_to():
            low = state.min_completion_betting_or_raising_to_amount
            high = state.max_completion_betting_or_raising_to_amount
            info += f" · 레이즈 {low}~{high}"
        self.say(info)

    def _apply(self, state: State, words: list[str]) -> bool:
        if words == ["f"] and state.can_fold():
            state.fold()
        elif words == ["c"]:
            state.check_or_call()
        elif words == ["a"]:
            if state.can_complete_bet_or_raise_to():
                state.complete_bet_or_raise_to(state.max_completion_betting_or_raising_to_amount)
            else:
                state.check_or_call()
        elif len(words) == 2 and words[0] == "r" and words[1].isdigit():
            if int(words[1]) % CHIP_UNIT:
                raise ValueError(f"금액은 {CHIP_UNIT} 단위로 입력해 주세요")
            state.complete_bet_or_raise_to(int(words[1]))
        else:
            return False
        return True

    def _yes(self, prompt: str) -> bool:
        return self.ask(prompt).strip().lower().startswith("y")

    def _show_new_operations(self, state: State) -> None:
        operations = state.operations[self.seen:]
        self.seen = len(state.operations)
        for op in operations:
            line = self._describe(op)
            if line:
                self.say("  " + line)

    def _describe(self, op) -> str | None:
        who = self.names[op.player_index] if hasattr(op, "player_index") else None
        if isinstance(op, BoardDealing):
            return f"보드: {cards_text(op.cards)}"
        if isinstance(op, (AntePosting, BlindOrStraddlePosting)):
            return None  # 판 시작 안내에 이미 나온다
        if isinstance(op, Folding):
            return f"{who}: 폴드"
        if isinstance(op, CheckingOrCalling):
            return f"{who}: " + (f"콜 {op.amount}" if op.amount else "체크")
        if isinstance(op, CompletionBettingOrRaisingTo):
            return f"{who}: {op.amount}까지 베팅/레이즈"
        if isinstance(op, HoleCardsShowingOrMucking):
            return f"{who}: " + (cards_text(op.hole_cards) + " 공개" if op.hole_cards else "머크")
        if isinstance(op, ChipsPushing):
            won = [f"{self.names[i]} +{amount}" for i, amount in enumerate(op.amounts) if amount]
            return "팟 획득: " + ", ".join(won)
        return None
