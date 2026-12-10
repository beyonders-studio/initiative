"""Compiling a Typst document to a PDF, in a worker process, for
:mod:`worker_host`.

The host loads this module by path and calls :func:`start` with ``<threads>
<address space bytes>``; this imports the standard library and typst-py and
nothing of Initiative.

A request is ``typst.compile``'s keyword arguments, its ``output`` the path the
PDF is written to: the template, the compile root holding the files it reads,
the data as ``sys_inputs`` and the font folders. The answer is ``{}`` once the
file is written, or ``{"error"}`` for a document Typst refuses. The fonts of a
set of folders are loaded once and kept for the next compile that names the
same ones.

Typst lays a document out on ``<threads>`` threads, and the process's address
space is bounded where the platform allows it. A compile past it ends the
process; one Python runs out of memory for is answered with ``"replace":
true``, and the worker exits.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Callable
from typing import Any

import typst


def start(arguments: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Set the process's bounds, and answer requests within them."""
    threads, address_space = arguments
    # Typst reads it as it lays out its first document. Each thread takes a
    # memory arena of its own, which a thread per core makes most of the
    # address space; two lay a document out as fast as sixteen.
    os.environ["RAYON_NUM_THREADS"] = threads
    try:
        import resource

        limit = int(address_space)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except ImportError, ValueError, OSError:
        pass

    @functools.lru_cache(maxsize=1)
    def fonts(paths: tuple[str, ...], system: bool) -> typst.Fonts:
        return typst.Fonts(include_system_fonts=system, font_paths=list(paths))

    def answer(request: dict[str, Any]) -> dict[str, Any]:
        try:
            request["font_paths"] = fonts(
                tuple(request.get("font_paths") or ()),
                not request.pop("ignore_system_fonts", False),
            )
            typst.compile(**request)
        except MemoryError:
            return {"error": "the document ran out of memory", "replace": True}
        except Exception as error:  # every refusal is one answer
            return {"error": str(error) or type(error).__name__}
        return {}

    return answer
