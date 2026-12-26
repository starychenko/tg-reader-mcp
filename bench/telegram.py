"""The one stand-in for Telegram that all three servers talk to: a client of Telethon whose requests are answered from world.py instead of being
sent. The iterators, messages and dialogs above them are Telethon's own, in the version each server has pinned."""
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.tl import types as T

import world

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NEW = 2          # messages not read yet in every chat
_FILE = Path(__file__).with_name(world.PRICES)


def _media(title: str, text: str):
    if (title, text) != world.PRICES_IN:
        return None
    return T.MessageMediaDocument(document=T.Document(
        id=1, access_hash=1, file_reference=b"", date=world.START, mime_type=XLSX, size=_FILE.stat().st_size, dc_id=2,
        attributes=[T.DocumentAttributeFilename(world.PRICES)]))


class StandIn(TelegramClient):
    """A request it does not know is an error, and is named in stderr."""
    up = False

    def __init__(self, *_, **__):
        super().__init__(StringSession(), 1, "x")
        names = {chat[0]: chat[3] for chat in world.CHATS.values()}
        self.people = [T.User(id=n, first_name=name.split()[0], last_name=name.split()[1], access_hash=1, is_self=n == world.ME,
                              contact=n != world.ME, username=names.get(n)) for n, name in world.PEOPLE.items()]
        self.groups = [T.Channel(id=utils.resolve_id(chat[0])[0], title=title, username=chat[3], access_hash=1, megagroup=True,
                                 photo=T.ChatPhotoEmpty(), date=world.START - timedelta(days=400), participants_count=len(chat[2]))
                       for title, chat in world.CHATS.items() if chat[0] < 0]
        self.entities = {utils.get_peer_id(e): e for e in (*self.people, *self.groups)}
        self.said = {world.IDS[title]: [T.Message(id=n, peer_id=utils.get_peer(world.IDS[title]), from_id=T.PeerUser(author), date=date,
                                                  message=text, out=author == world.ME, media=_media(title, text))
                                        for n, date, author, text in reversed(ms)]
                     for title, ms in world.MESSAGES.items()}      # the newest first, as Telegram gives them

    async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
        answer = getattr(self, "on_" + type(request).__name__, None)
        if not answer:
            print("not answered:", type(request).__name__, file=sys.stderr)
            raise ValueError(f"the stand-in does not know {type(request).__name__}")
        return answer(request)

    async def connect(self):
        self.up = True

    async def disconnect(self):
        self.up = False

    def is_connected(self):
        return self.up

    async def run_until_disconnected(self):
        await asyncio.Event().wait()

    async def is_user_authorized(self):
        return True

    async def get_me(self, *_, **__):
        return self.entities[world.ME]

    async def get_entity(self, entity):
        """By a number, a @name, a peer or the entity itself."""
        if isinstance(entity, str) and not entity.lstrip("-").isdigit():
            found = [e for e in self.entities.values() if e.username == entity.lstrip("@") or e.id == world.ME and entity in ("me", "self")]
            if not found:
                raise ValueError(f"no user has {entity} as username")
            return found[0]
        return self.entities[self._id(entity)]

    async def get_input_entity(self, peer):
        return utils.get_input_peer(await self.get_entity(peer))

    async def download_media(self, message, file=None, **_):
        return _FILE.read_bytes() if file is bytes else str(file) if Path(file).write_bytes(_FILE.read_bytes()) else None

    # ---------- the answers ----------
    @staticmethod
    def _id(peer) -> int:
        return world.ME if isinstance(peer, T.InputPeerSelf) else int(peer) if isinstance(peer, int | str) else utils.get_peer_id(peer)

    def _with(self, cls, messages: list, **more):
        """With everybody who is in the world: a client takes those it needs."""
        return cls(messages=messages, users=self.people, chats=self.groups, **more)

    def _slice(self, messages: list, r):
        page = [m for m in messages if (not r.offset_id or m.id < r.offset_id) and (not r.max_id or m.id < r.max_id) and m.id > r.min_id]
        return self._with(T.messages.MessagesSlice, page[max(r.add_offset, 0):][:r.limit], count=len(messages), topics=[])

    def _found(self, messages: list, r) -> list:
        """By a part of a word. The real search is on Telegram's servers, so nothing is said here of how well a live search finds."""
        wanted = T.InputMessagesFilterDocument if isinstance(r.filter, T.InputMessagesFilterDocument) else None
        return [m for m in messages if r.q.lower() in m.message.lower() and (not wanted or m.media)]

    def on_GetHistoryRequest(self, r):
        ms = self.said.get(self._id(r.peer), [])
        return self._slice([m for m in ms if r.offset_id or not r.offset_date or m.date < r.offset_date], r)

    def on_SearchRequest(self, r):
        return self._slice(self._found(self.said.get(self._id(r.peer), []), r), r)

    def on_SearchGlobalRequest(self, r):
        ms = sorted(self._found([m for ms in self.said.values() for m in ms], r), key=lambda m: m.date, reverse=True)
        return self._with(T.messages.Messages, [] if r.offset_id else ms[:r.limit], topics=[])

    def on_GetMessagesRequest(self, r):
        """Of a channel, or of the private chats, whose numbers are one row."""
        ms = self.said[self._id(r.channel)] if hasattr(r, "channel") else [m for chat, ms in self.said.items() if chat > 0 for m in ms]
        have = {m.id: m for m in ms}
        return self._with(T.messages.Messages, [have.get(getattr(i, "id", i)) or T.MessageEmpty(getattr(i, "id", i)) for i in r.id], topics=[])

    def _dialogs(self, cls, chats, **more):
        rows = [T.Dialog(peer=utils.get_peer(c), top_message=self.said[c][0].id, read_inbox_max_id=self.said[c][NEW].id,
                         read_outbox_max_id=self.said[c][0].id, unread_count=NEW, unread_mentions_count=0, unread_reactions_count=0,
                         unread_poll_votes_count=0, notify_settings=T.PeerNotifySettings()) for c in chats]
        return self._with(cls, [self.said[c][0] for c in chats], dialogs=rows, **more)

    def on_GetDialogsRequest(self, r):
        order = sorted(self.said, key=lambda c: self.said[c][0].date, reverse=True)
        at = 0 if isinstance(r.offset_peer, T.InputPeerEmpty) else order.index(self._id(r.offset_peer)) + 1
        return self._dialogs(T.messages.DialogsSlice, [] if r.folder_id else order[at:at + r.limit], count=len(order))

    def on_GetPeerDialogsRequest(self, r):
        return self._dialogs(T.messages.PeerDialogs, [self._id(p.peer) for p in r.peers], state=self.on_GetStateRequest(r))

    def on_GetDialogFiltersRequest(self, _):
        """One folder, "Work", with all the chats."""
        return T.messages.DialogFilters(filters=[T.DialogFilter(id=2, title=T.TextWithEntities("Work", []), pinned_peers=[], exclude_peers=[],
                                                                include_peers=[utils.get_input_peer(self.entities[c]) for c in self.said])])

    def on_GetNotifySettingsRequest(self, _):
        return T.PeerNotifySettings()

    def on_GetStateRequest(self, _):
        return T.updates.State(pts=1, qts=0, date=world.START, seq=1, unread_count=0)

    def on_GetNearestDcRequest(self, _):
        return T.NearestDc(country="", this_dc=2, nearest_dc=2)
