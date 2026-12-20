"""The validated Memory OS ai logo (3D cube), as the MCP ``icons`` of the server and of its tools.

MCP 2025-11-25 carries icons on ``Implementation`` (``serverInfo``) and on ``Tool``; a client shows them or ignores them.
They are embedded as ``data:`` URIs: nothing is fetched, so the logo works offline and tells no third party that the
server is in use. PNG, the format every client that renders icons must support. The tools carry the logo too because
the Claude desktop app reads the icons of the TOOLS of a local server (``data:`` only, 131072 characters at most each),
not those of ``serverInfo``; the small size keeps ``tools/list`` light.

Both images are ``docs/assets/memory-os-ai-logo-512.png`` (sha256 64dc9ececd425eaf...) resized (Lanczos) to 64 and
128 pixels and reduced to a 64-colour palette. Standard library only, no I/O.
"""
from __future__ import annotations

WEBSITE_URL = "https://memory-os-ai.dev/"
_PREFIX = "data:image/png;base64,"
_LOGO_64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAMAAACdt4HsAAAA/1BMVEUAAABaWmL6+vtjY2oAAACmpa6ZmaJISEwmJilUVVkVFRczNjr+UlLs"
    "7O78TEyUlJ08PUK1trkAAAAAAACFhYx9fYXGxsd3d3i3NDPV1dZsISJqHBxSFxgbIiUdHiEAAAAAAADLOTnUQkJUYWc0EBCrLi5APj8AAABh"
    "X2fe3uCfqao0Dg8/R02gnqdfJiYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgXfdEAAAAQHRSTlP+////AP//////////////"
    "///LTf//////////////kin///////9h/////////wAAAAAAAAAAAAAAAAAAAAAABPadIgAAA3VJREFUeNqll4l24jAMRW1cx1uYrIQQ1jJA"
    "15n//7yR5KSl02M3EJ8WDsu7SHqyErOHYVX7ko1c5b76kLH++Wm0umc8fQEcbpQT4vAJqNhdqxoAd+o9AQAHdvc6EKC8H1AioGITVgWAcgqg"
    "fGDRAOxytVraaAhsH/l0+TKDtVpGvrJn4QwMiOf0NzPhHILBC6MkElAvlRH2ptrYJegaj0B5A6SlvUG+8j8NiCTx8jnWYiyi9gL8N1SK4VU9"
    "6tebwqhiRuv10h2P3eXVvyqUKZoforDeOKkQIS+bxxTW4+YiUe4r8hJDLMk1rHvj9Bblv2AhYqtdM+s/nIf7QlDxyDin3DUAXnpTsZgipM+1"
    "RcRgXKE2LabQbjChwdRG7EyIoIQBRNH7TmX727YdlbTvi0Jok8mQG4pzwXXExgV8J5FJsggDAGGtFn0joXHeVMqdO61Bnsg4QCvuazEY501d"
    "wQdSuDGAXGAtlPK5+1oopVUme0A4BWE8wHCByc+H7TxXzGYyyTwgC0ZgjeCGA4BzI7R2vakrYTlkk0HsAMgSmelgJ2kjBAEgEEemNg3knhU8"
    "p+QBIDNlQ82sjGaa274UDh7gDQa5J5IrD9Agd3W4BkKBwg0ReE8KVHKfgmEgl1EXhGJsC7XgA8CQElOQ2TtjC6jlD420W3dYi0+Aj6ColV2v"
    "HeGigOftY3pcM22dN9WQcXwH8mPajmmkbZv+QgSZ6lNA4zZHePvsGym4mcQAgCGw6U01ZBzb4GwYIghOlBx243MP6ByZqlWCxvE1vYkAmQQH"
    "irY2/4igc95Ub9xvDzi7IhE77ULXMpEDwn4AyFRb4yboAe0W5CI2UHhuWUfpEsDgHkbjCJCmHVzyIIdoI3HLTi1+90sfACBNz2/M4kCK2ogd"
    "9G5P7XfA+W274CMaCYIWkMiJfQEYdtqKP2MnEjw8595UaiQyTkiZDBMpVMT+N/t5YMlUbcg464Z54OMJNQL24udAAVPVLifjhnmAjVTnkasr"
    "IDCFYR6AqWCclFeAqJwQLPfbkBpJWC2xkQgAQ9XmY24RFG3DvpH6gYL9JGs98hYFri3fBoqUtbrhLkub3RUAUnA3yT3jeiZG1GXMER9BrPJl"
    "9FYXTTVF1Lh9/GYbZoyO515Nv92ffuCYfOSZfuiafOybfvCcfvS95/Bd/Xd6v/v4/w93MD4gb23IigAAAABJRU5ErkJggg=="
)
_LOGO_128 = (
    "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"
)


def server_icons() -> list:
    """The ``icons`` of ``serverInfo``: the logo in both sizes."""
    from mcp.types import Icon
    return [Icon(src=_PREFIX + _LOGO_128, mimeType="image/png", sizes=["128x128"]),
            Icon(src=_PREFIX + _LOGO_64, mimeType="image/png", sizes=["64x64"])]


def tool_icons() -> list:
    """The ``icons`` of a tool: the small logo only."""
    return server_icons()[1:]
