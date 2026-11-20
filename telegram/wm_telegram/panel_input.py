"""panel_input.py - the client of the panel's internal input route.

Stub: wired by task G2. Every send answers "offline".
"""


class PanelInput:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url
        self.token = token

    def send_text(self, session_id: int, text: str) -> str:
        return "offline"

    def send_keys(self, session_id: int, keys: str) -> str:
        return "offline"
