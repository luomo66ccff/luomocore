from app.brain.store import list_events


def search_events(project: str | None = None, event_type: str | None = None,
                  severity: str | None = None, q: str | None = None, limit: int = 100):
    return list_events(limit=limit, project=project, event_type=event_type, severity=severity, q=q)
