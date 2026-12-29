"""Voice sessions with the coding agent (D-137): open, resume, take turns, interrupt.

The answer to a turn comes back through the agent's Stop hook, to the daemon, never
from here: every call returns as soon as the agent has the request.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import uuid4

from orfeo.application.ports import AgentHost, Clock, ConversationIndex, Failure, SessionWindow
from orfeo.domain.conversation import RUNNING_LIMIT, Conversation, Kept, find, pet
from orfeo.domain.language import Language
from orfeo.domain.providers import DataKind, Privacy, Trust

_UNTITLED = {Language.ES: "sesión", Language.EN: "session"}


@dataclass(frozen=True, slots=True)
class Joined:
    """A session opened or resumed. `unkept` says why the index could not record it:
    the session runs regardless, but cannot be found by title later. `unshown`, why its
    window could not be closed or shown (D-138), which stops nothing either. `focused`
    says the session already ran, in the project asked for, and was only focused
    (D-169)."""

    conversation: Conversation
    unkept: Failure | None = None
    unshown: Failure | None = None
    focused: bool = False


def _new_id() -> str:
    return str(uuid4())


@dataclass(frozen=True, slots=True, kw_only=True)
class Conversations:
    host: AgentHost
    index: ConversationIndex
    clock: Clock
    directory: str
    """Where a new session runs without a project: a directory the agent already
    trusts, or it asks first."""
    privacy: Privacy
    projects: Mapping[str, str] = field(default_factory=dict[str, str])
    """`[session.projects]`: each project's name, mapped to the directory a session
    opened in it runs in."""
    new_id: Callable[[], str] = field(default=_new_id)
    window: SessionWindow | None = None
    """Shows the session on screen (D-138); None where nothing can."""
    show_window: bool = False
    """`[session] show_window`: show it whenever a session opens or resumes."""
    icons: Mapping[str, str] = field(default_factory=dict[str, str])
    """Each project's icon (D-169): set in `[session.projects]`, else its pet."""
    phrases: Mapping[str, str] = field(default_factory=dict[str, str])
    """How each project is said, its name and its `say` forms, mapped to its name: a turn
    that starts with one goes to that project's session (D-170)."""
    limit: int = RUNNING_LIMIT

    def refusal(self) -> Failure | None:
        """Why no session may run: the agent's model is in the cloud, and the policy keeps
        `session` closer. Checked on every call, so a reload that lowers it stops the next
        turn."""
        if self.privacy.allows(DataKind.SESSION, Trust.CLOUD):
            return None
        cap = self.privacy.max_trust.get(DataKind.SESSION, Trust.LOCAL)
        return Failure(
            f"a session sends what you say to the cloud, but privacy.max_trust.session is {cap}"
        )

    def open(
        self,
        title: str | None,
        language: Language,
        project: str | None = None,
        running: Sequence[Conversation] = (),
    ) -> Joined | Failure:
        """A new session, in `project` if one is named. A project runs one session
        (D-169): one of `running` there is focused instead, its agent started again if it
        has gone; and no more than `limit` run at once."""
        directory = self._directory(project)
        if isinstance(directory, Failure):
            return directory
        there = next((one for one in running if project and one.project == project), None)
        if there is not None:
            return self._focused(there)
        kept = self.index.kept()
        if isinstance(kept, Failure):
            return kept
        if (full := self._full(running, kept)) is not None:
            return full
        named = title.strip() if title is not None else ""
        untitled = project or f"{_UNTITLED[language]} {len(kept) + 1}"
        conversation = Conversation(self.new_id(), named or untitled, directory, project=project)
        if (failure := self.host.start(conversation, resume=False)) is not None:
            return failure
        now = self.clock.now()
        return Joined(
            conversation, self._kept(Kept(conversation, now, now)), self._joined(conversation)
        )

    def resume(self, said: str | None, running: Sequence[Conversation] = ()) -> Joined | Failure:
        """The session `said` names, or the most recent without a name, running again:
        within `limit` with those `running`, and alone in its project (D-169)."""
        if (refused := self.refusal()) is not None:
            return refused
        kept = self.index.kept()
        if isinstance(kept, Failure):
            return kept
        found = find(kept, said) if said else (kept[0] if kept else None)
        if found is None:
            return Failure("no session by that name" if said else "no session to resume")
        conversation = found.conversation
        if (barred := self._barred(conversation, running, kept)) is not None:
            return barred
        if not self.host.running(conversation) and (
            failure := self.host.start(conversation, resume=True)
        ):
            return failure
        kept = self._kept(replace(found, used=self.clock.now()))
        return Joined(conversation, kept, self._joined(conversation))

    def still_running(self) -> tuple[Conversation, ...] | Failure:
        """The kept sessions whose agents still run in the host, for a daemon started
        again to adopt (D-174): the most recently used first, one per project, at most
        `limit`; none while the policy refuses sessions."""
        if self.refusal() is not None:
            return ()
        kept = self.index.kept()
        if isinstance(kept, Failure):
            return kept
        found: list[Conversation] = []
        for one in sorted(kept, key=lambda kept: kept.used, reverse=True):
            if len(found) >= self.limit:
                break
            conversation = one.conversation
            project = conversation.project
            if project and any(other.project == project for other in found):
                continue
            if self.host.running(conversation):
                found.append(conversation)
        return tuple(found)

    def turn(self, conversation: Conversation, text: str) -> Failure | None:
        """Send `text` as the next turn, starting the agent again if it has gone."""
        if (refused := self.refusal()) is not None:
            return refused
        if not self.host.running(conversation) and (
            failure := self.host.start(conversation, resume=True)
        ):
            return failure
        return self.host.prompt(conversation, text)

    def interrupt(self, conversation: Conversation) -> Failure | None:
        return self.host.interrupt(conversation)

    def close(self, conversation: Conversation) -> Failure | None:
        """Stop the agent of `conversation` (D-169), if it is still there: the index keeps
        it, to be resumed."""
        if not self.host.running(conversation):
            return None
        return self.host.stop(conversation)

    def pet(self, conversation: Conversation) -> str:
        """The icon `conversation` is shown with (D-169): its project's, set or picked by
        its name; a session without a project picks one by its title."""
        project = conversation.project
        if project is not None and project in self.icons:
            return self.icons[project]
        return pet(conversation.name)

    def _directory(self, project: str | None) -> str | Failure:
        """Where a session in `project` runs, once the policy allows sessions at all."""
        if (refused := self.refusal()) is not None:
            return refused
        directory = self.directory if project is None else self.projects.get(project)
        if directory is None:
            return Failure(f"no project {project!r} in [session.projects]")
        return directory

    def _focused(self, there: Conversation) -> Joined | Failure:
        """The session already running in the project asked for, focused, its agent
        started again if it has gone."""
        if not self.host.running(there) and (failure := self.host.start(there, resume=True)):
            return failure
        return Joined(there, unshown=self._joined(there), focused=True)

    def _barred(
        self, conversation: Conversation, running: Sequence[Conversation], kept: Sequence[Kept]
    ) -> Failure | None:
        """Why `conversation`, not among those `running`, may not run with them: another
        runs in its project, or `limit` already run."""
        if any(one.id == conversation.id for one in running):
            return None
        project = conversation.project
        rival = next((one for one in running if project and one.project == project), None)
        if rival is not None:
            return Failure(f"project {project} already runs session {rival.title!r}")
        return self._full(running, kept)

    def _full(self, running: Sequence[Conversation], kept: Sequence[Kept]) -> Failure | None:
        """Why one more session may not run: `limit` already do, and the one idle longest,
        the one the index last used longest ago, would have to close first."""
        if len(running) < self.limit:
            return None
        used = {one.conversation.id: one.used for one in kept}
        never = datetime.min.replace(tzinfo=UTC)
        idlest = min(running, key=lambda one: used.get(one.id, never))
        return Failure(
            f"{len(running)} sessions already run: close {idlest.name}, idle longest, first"
        )

    def switch(self, conversation: Conversation, *, auto: bool) -> Joined | Failure:
        """Run the agent in auto mode, or back in the default one (D-167): a running
        agent starts again in it, one that has gone starts in it at the next turn, and
        the index keeps it, so a resume or a daemon restart still knows it."""
        if (refused := self.refusal()) is not None:
            return refused
        switched = replace(conversation, auto=auto)
        if switched == conversation:
            return Joined(conversation)
        kept = self.index.kept()
        if isinstance(kept, Failure):
            return kept
        found = next((one for one in kept if one.conversation.id == conversation.id), None)
        if self.host.running(conversation):
            # Claude Code keeps a session only once it has answered: before that there
            # is nothing to resume, and the same id starts it anew.
            answered = found is not None and bool(found.summary)
            if (failure := self.host.restart(switched, resume=answered)) is not None:
                return failure
        now = self.clock.now()
        record = (
            Kept(switched, now, now) if found is None else replace(found, conversation=switched)
        )
        unshown = self.window.reopen(switched) if self.window and self.show_window else None
        return Joined(switched, self._kept(record), unshown)

    def show(self, conversation: Conversation) -> Failure | None:
        """Bring the session's window up: focused if open, else opened."""
        if self.window is None:
            return Failure("no window can show a session here")
        return self.window.show(conversation)

    def reattach(self, conversation: Conversation) -> Failure | None:
        """The session's window showing `conversation`: any open closes, one opens on it
        (D-176)."""
        if self.window is None:
            return Failure("no window can show a session here")
        return self.window.reopen(conversation)

    def follow(self, conversation: Conversation) -> Failure | None:
        """The session's window, if open, showing `conversation`, focused now (D-175)."""
        return None if self.window is None else self.window.follow(conversation)

    def hide(self) -> Failure | None:
        """Close the session's window, if open; the session goes on."""
        return None if self.window is None else self.window.hide()

    def _joined(self, conversation: Conversation) -> Failure | None:
        """A window still open may show the session joined before: it closes, and one
        opens on this session only if `show_window` says so."""
        if self.window is None:
            return None
        if self.show_window:
            return self.window.reopen(conversation)
        return self.window.hide()

    def answered(self, conversation: Conversation, summary: str) -> Failure | None:
        """Note that `conversation` just answered: it becomes the most recent, so "retoma
        la sesión" finds the one last talked to, and `summary` says what it was about."""
        kept = self.index.kept()
        if isinstance(kept, Failure):
            return kept
        found = next((one for one in kept if one.conversation.id == conversation.id), None)
        if found is None:
            now = self.clock.now()
            found = Kept(conversation, now, now)
        line = " ".join(summary.split())
        return self._kept(replace(found, used=self.clock.now(), summary=line))

    def _kept(self, kept: Kept) -> Failure | None:
        failure = self.index.keep(kept)
        return None if failure is None else Failure(f"session not kept: {failure}")
