FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_INDEX=1 \
    PYTHONPATH=/workspace/environment
WORKDIR /workspace

# Solver image: starting business code, fixtures, database schema
# and the instruction only.  Tests, solution patches, checkpoints,
# milestones and audit material never enter this image, and the
# standard library only codebase needs nothing installed, so the
# build is offline once the pinned base image is present.
COPY environment/app ./environment/app
COPY environment/fixtures ./environment/fixtures
COPY environment/db ./environment/db
COPY instruction.md ./instruction.md

CMD ["python3", "-m", "app", "environment/fixtures/events.jsonl", "/tmp/commerce-out"]
