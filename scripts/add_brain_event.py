import argparse

from app.brain.models import BrainEvent
from app.brain.store import add_event


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--event-type", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--project")
    parser.add_argument("--content")
    parser.add_argument("--severity", default="info")
    parser.add_argument("--tags")
    args = parser.parse_args()
    event_id = add_event(BrainEvent(
        source=args.source,
        project=args.project,
        event_type=args.event_type,
        title=args.title,
        content=args.content,
        severity=args.severity,
        tags=args.tags,
    ))
    print(event_id)


if __name__ == "__main__":
    main()
