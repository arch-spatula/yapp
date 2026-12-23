"""합법 액션 중 하나를 무작위로 고르는 봇."""

import random

from pokerkit import State

from simulations.hand import chip_unit


class RandomBot:
    def __init__(self, rng: random.Random):
        self.rng = rng

    def act(self, state: State) -> None:
        choices = ["call"]
        if state.can_fold():
            choices.append("fold")
        if state.can_complete_bet_or_raise_to():
            choices.append("raise")

        choice = self.rng.choice(choices)
        if choice == "fold":
            state.fold()
        elif choice == "raise":
            amount = self.rng.randrange(
                state.min_completion_betting_or_raising_to_amount,
                state.max_completion_betting_or_raising_to_amount + 1,
                chip_unit(state),
            )
            state.complete_bet_or_raise_to(amount)
        else:
            state.check_or_call()
