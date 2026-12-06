"""LeadAssist Module 4: Automated Workflow and Change Management.

Self-contained package. Mount it from the host app with one call after the host's functions are defined:

    module4.install(app, module4.Host(db=db, current_user=current_user, ...))
"""
from __future__ import annotations

from .host import Host


def install(app, host: Host, *, start_scheduler: bool = True) -> None:
    from . import automation, db, host as host_module, router, store  # noqa: F401 - automation registers its stage listener

    host_module.set_host(host)
    store.reset_clock_cache()
    with db.reader():
        pass  # creates the m4_* tables
    app.include_router(router.router)
    if start_scheduler:
        automation.start_scheduler()


__all__ = ["Host", "install"]
