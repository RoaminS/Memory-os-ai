"""4.5.0, Lot 4 (Codex, r3, r4): how a test says that it calls as the local owner, besides ``server.local_call``.

Nobody is the owner by default in a test. A test that plays a tool itself says so in its own call: ``server.local_call(name,
arguments)``, or, for what is awaited, :func:`call_tool_as_owner`; a session of ``server.server`` in memory, which has no transport
to name its caller, runs :data:`server_as_owner`. Each one makes ONE call, in a copy of the context, and gives the hand back:
nothing here can be opened and left open, by a fixture or by anything else. ``nobody_is_named_450`` checks, on the first line of
the body of every test, that nobody was named. Not a test module."""
from __future__ import annotations

import asyncio
from contextvars import copy_context

from memory_os_v4 import authorization, server


def as_owner(function, *args):
    """``function(*args)``, called by the local owner; the caller of the test itself does not change."""
    context = copy_context()
    context.run(authorization.principal.set, authorization.LOCAL_OWNER)
    return context.run(function, *args)


async def _awaited_as_owner(function, *args):
    context = copy_context()
    context.run(authorization.principal.set, authorization.LOCAL_OWNER)
    return await asyncio.get_running_loop().create_task(function(*args), context=context)


async def call_tool_as_owner(name: str, arguments: dict):
    return await _awaited_as_owner(server.call_tool, name, arguments)


class _ServerAsOwner:
    """``server.server``, whose sessions are the owner's."""

    def __getattr__(self, name):
        return getattr(server.server, name)

    async def run(self, *args):
        return await _awaited_as_owner(server.server.run, *args)


server_as_owner = _ServerAsOwner()
