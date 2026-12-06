"""Deployment controls for accepting new submission history."""

import os


def submission_writes_enabled(course_name: str) -> bool:
    configured_courses = os.environ.get("MANYTASK_SUBMISSION_WRITE_COURSES")
    if configured_courses is None:
        return True
    return course_name in {name.strip() for name in configured_courses.split(",") if name.strip()}
