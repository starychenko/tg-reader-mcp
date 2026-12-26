"""The light edition with a Telegram of the checks in place of the real one: python tests/lite_program.py [command ...]"""
import asyncio
import os
import sys
from functools import cache
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from reader.lite import home  # noqa: E402

FOLDER = "Work"


@cache
def telegram():
    """The class; imported as late as the program itself imports Telethon."""
    os.environ.setdefault("DATABASE_URL", "")
    import collector as C
    from telethon import errors
    T, TEAM, SAFE, OLENA, ME = C.T, C.TEAM, C.OTHER, C.OLENA, C.ME

    class Telegram(C.Telegram):
        """One account whose session is in the file: "good", or "dead" once Telegram has ended it. It writes down who is
        connected and since when: two at once would cost the session."""

        def __init__(self, session: str = "good"):
            super().__init__()
            self.key, self.diary = session, home.HOME / "connections.txt"
            self.chats = {TEAM: [C.message(TEAM, i, f"plan number {i}", days=0.01) for i in range(1, 6)],
                          SAFE: [C.message(SAFE, 1, "the code of the safe")],
                          OLENA: [C.message(OLENA, 7, "a private question")]}
            self.dialogs = [TEAM, SAFE, OLENA]
            self.unread = {OLENA: {"unread_count": 1, "read_inbox_max_id": 6}}
            self.filters = [T.DialogFilter(id=2, title=T.TextWithEntities(FOLDER, []), pinned_peers=[],
                                           include_peers=[C.peer(TEAM), C.peer(SAFE)], exclude_peers=[])]
            self.over = asyncio.Event()

        def note(self, what: str) -> None:
            with self.diary.open("a", encoding="utf-8") as f:
                f.write(f"{what} {os.getpid()}\n")

        async def connect(self):
            self.note("connect")

        async def disconnect(self):
            self.note("disconnect")

        async def is_user_authorized(self):
            return self.key != "dead"

        async def get_me(self, *_, **__):
            return self.entities[ME]

        async def run_until_disconnected(self):
            await self.over.wait()

        def contacts_SearchRequest(self, r):
            """In all of Telegram there is one channel."""
            found = T.Channel(id=701, title="Garden news", username="garden_news", photo=T.ChatPhotoEmpty(), access_hash=1, date=C.NOW, broadcast=True, participants_count=1234)
            self.entities[-1000000000701], self.chats[-1000000000701] = found, [C.message(-1000000000701, 9, "tomatoes in june")]
            return T.contacts.Found(my_results=[], results=[T.PeerChannel(701)], chats=[found], users=[])

        def updates_GetStateRequest(self, r):
            if self.key == "dead":
                raise errors.AuthKeyUnregisteredError(r)
            return super().updates_GetStateRequest(r)
    return Telegram


def main() -> None:
    from reader.lite import cli
    load = home.load

    def prepare() -> None:
        from reader.lite import reading
        reading.make_client = telegram()
        reading.SETTLE = 0.2

    def load_and_replace() -> None:   # not before the settings are read: what is imported here reads them
        load()
        try:
            from reader.lite import run
        except ValueError:
            return   # a mistake in the settings: the program tells of it itself
        behind = run.behind

        async def with_telegram(pool) -> None:
            await asyncio.to_thread(prepare)
            await behind(pool)
        run.behind = with_telegram
    home.load = load_and_replace
    cli.main()


if __name__ == "__main__":
    main()
