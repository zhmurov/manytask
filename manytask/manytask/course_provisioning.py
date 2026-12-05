from dataclasses import replace
from typing import Callable

from .abstract import RmsApi, RmsApiException
from .course import Course, CourseProvisioning
from .sourcecraft import SourceCraftApi


def provision_course_step(rms: RmsApi, course: Course) -> CourseProvisioning | None:
    plan = course.provisioning
    if plan is None:
        return None

    group = course.gitlab_course_group
    public_repo = course.gitlab_course_public_repo
    students_group = course.gitlab_course_students_group
    private_repo = plan.private_repo_path
    if private_repo is not None and plan.provider == "gitlab":
        private_repo = f"{group}/{private_repo}"
    resources = {
        "course group": (group, True),
        "public repository": (public_repo, False),
        "students group": (students_group, True),
    }
    if private_repo is not None:
        resources["private repository"] = (private_repo, False)
    _verify_course_resources(rms, plan.resources, resources)

    if plan.next_step == "CI variables":
        if plan.provider == "sourcecraft" and private_repo is not None:
            private_repo = f"id:{plan.resources['private repository']}"
        rms.configure_course_manytask_token(public_repo, students_group, course.token, private_repo, resume=True)
        return None

    operations: dict[str, Callable[[], object]] = {
        "course group": lambda: rms.create_course_group(plan.parent_group_id, course.course_name, plan.course_slug),
        "public repository": lambda: rms.create_public_repo(group, public_repo),
        "students group": lambda: rms.create_students_group(
            students_group, parent_group_id=int(plan.resources["course group"])
        ),
    }
    if plan.private_repo_path is not None:
        repo_path = plan.private_repo_path
        operations["private repository"] = lambda: rms.create_private_repo(
            group,
            repo_path,
            public_repo,
            students_group,
            course.course_name,
            plan.template_language,
            provisioning_id=plan.operation_id,
        )

    next_step = plan.next_step
    result = operations[next_step]()
    path, is_group = resources[next_step]
    resource_id = rms.provisioning_resource_id(path, is_group=is_group)
    if resource_id is None or next_step == "course group" and str(result) != resource_id:
        raise RmsApiException(f"The {next_step} could not be verified at the reserved path")

    if next_step == "private repository" and isinstance(rms, SourceCraftApi):
        course.private_repo = rms.course_repository(path, resource_id, provisioning_id=plan.operation_id)
    return replace(plan, resources={**plan.resources, next_step: resource_id})


def _verify_course_resources(rms: RmsApi, resource_ids: dict[str, str], resources: dict[str, tuple[str, bool]]) -> None:
    for resource, expected in resource_ids.items():
        path, is_group = resources[resource]
        if rms.provisioning_resource_id(path, is_group=is_group) != expected:
            raise RmsApiException(f"The previously provisioned {resource} no longer matches the reserved course")
