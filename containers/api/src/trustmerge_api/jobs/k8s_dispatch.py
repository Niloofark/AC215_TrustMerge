"""Start one cloud job attempt as a Kubernetes batch/v1 Job built from a mounted template."""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from urllib3.exceptions import HTTPError

if TYPE_CHECKING:
    # Only Kubernetes mode imports the SDK, when it checks the template at startup.
    from kubernetes.client import BatchV1Api
    from kubernetes.client.exceptions import ApiException

logger = logging.getLogger("trustmerge.api")

JOB_ID_LABEL = "trustmerge.dev/job-id"
JOB_ID_ENV = "TM_CLOUD_JOB_ID"
REQUEST_TIMEOUT_S = 15
REFUSED_STATUSES = frozenset({400, 403, 404, 422, 429})
_DNS_LABEL = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")

# confirmed: the Job exists; refused: it was not created; uncertain: it may exist.
DispatchOutcome = Literal["confirmed", "refused", "uncertain"]


class JobDispatcher(Protocol):
    def dispatch(self, job_id: str, attempt: int) -> DispatchOutcome: ...


def load_job_template(path: str | Path, namespace: str) -> dict[str, Any]:
    """Read and check the Job manifest for `namespace`; raise ValueError with a plain message if unusable."""
    try:
        template = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"TM_K8S_JOB_TEMPLATE {path} is not a readable JSON file") from None
    if not isinstance(template, dict):
        raise ValueError("TM_K8S_JOB_TEMPLATE must hold one JSON object")
    if template.get("apiVersion") != "batch/v1" or template.get("kind") != "Job":
        raise ValueError("TM_K8S_JOB_TEMPLATE must be a batch/v1 Job")
    metadata = template.get("metadata") or {}
    if not isinstance(metadata, dict) or metadata.get("name"):
        raise ValueError("TM_K8S_JOB_TEMPLATE must leave metadata.name empty")
    # A body namespace that differs from the URL's is a 400 after the launch is charged.
    if metadata.get("namespace") not in (None, "", namespace):
        raise ValueError(f"TM_K8S_JOB_TEMPLATE metadata.namespace must be unset or {namespace}")
    spec = template.get("spec")
    pod = (spec or {}).get("template") if isinstance(spec, dict) else None
    pod_spec = (pod or {}).get("spec") if isinstance(pod, dict) else None
    if not isinstance(pod_spec, dict):
        raise ValueError("TM_K8S_JOB_TEMPLATE must have spec.template.spec")
    # One pod, never retried: a retry is a new attempt the API counts against the quota.
    if not _is_int(spec.get("backoffLimit"), 0):
        raise ValueError("TM_K8S_JOB_TEMPLATE spec.backoffLimit must be the integer 0")
    for field in ("parallelism", "completions"):
        if field in spec and not _is_int(spec[field], 1):
            raise ValueError(f"TM_K8S_JOB_TEMPLATE spec.{field} must be the integer 1 or unset")
    if pod_spec.get("restartPolicy") != "Never":
        raise ValueError("TM_K8S_JOB_TEMPLATE spec.template.spec.restartPolicy must be Never")
    containers = pod_spec.get("containers")
    if not isinstance(containers, list) or len(containers) != 1 or not isinstance(containers[0], dict):
        raise ValueError("TM_K8S_JOB_TEMPLATE must have exactly one container")
    env = containers[0].get("env") or []
    if not isinstance(env, list) or any(not isinstance(e, dict) or e.get("name") == JOB_ID_ENV for e in env):
        raise ValueError(f"TM_K8S_JOB_TEMPLATE env must be a list without {JOB_ID_ENV}")
    _check_model(template)
    return template


def _is_int(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected  # rejects True, 0.0 and "0"


def _check_model(template: dict[str, Any]) -> None:
    """Fail at startup if a rendered Job would fail the SDK's V1Job check, which runs after the charge."""
    from kubernetes.client import V1Job
    from pydantic import ValidationError

    try:
        V1Job.model_validate(build_job(template, "0" * 16, 1))
    except ValidationError as exc:
        where = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors()[:3])
        raise ValueError(f"TM_K8S_JOB_TEMPLATE is not a valid V1Job ({where})") from None


def job_name(job_id: str, attempt: int) -> str:
    name = f"ms4-{job_id}-{attempt}"
    if len(name) > 63 or not _DNS_LABEL.fullmatch(name):
        # A ValueError, not CloudError: routes only make 16-hex ids, so this is a bug and answers 500.
        raise ValueError("job id does not make a valid Kubernetes name")
    return name


def build_job(template: dict[str, Any], job_id: str, attempt: int) -> dict[str, Any]:
    """A copy of the template named for this attempt, labelled and given the job id."""
    name = job_name(job_id, attempt)
    body = copy.deepcopy(template)
    metadata = body.setdefault("metadata", {})
    metadata["name"] = name
    metadata["labels"] = {**(metadata.get("labels") or {}), JOB_ID_LABEL: job_id}
    container = body["spec"]["template"]["spec"]["containers"][0]
    container["env"] = [*(container.get("env") or []), {"name": JOB_ID_ENV, "value": job_id}]
    return body


def _in_cluster_api() -> BatchV1Api:
    from kubernetes import client, config

    configuration = client.Configuration()
    config.load_incluster_config(client_configuration=configuration)
    configuration.retries = 0  # one request per attempt; the grace logic owns any new attempt
    return client.BatchV1Api(client.ApiClient(configuration))


class KubernetesDispatcher:
    """Creates one Job per attempt; `api` stands in for BatchV1Api in tests."""

    def __init__(self, template: dict[str, Any], namespace: str, api: BatchV1Api | None = None):
        self.template = template
        self.namespace = namespace
        self._api = api
        self._lock = threading.Lock()

    def api(self) -> BatchV1Api:
        with self._lock:
            if self._api is None:
                self._api = _in_cluster_api()
            return self._api

    def dispatch(self, job_id: str, attempt: int) -> DispatchOutcome:
        from kubernetes.client.exceptions import ApiException
        from kubernetes.config import ConfigException
        from pydantic import ValidationError

        body = build_job(self.template, job_id, attempt)
        try:
            api = self.api()
        except ConfigException:
            # No request was sent, so the attempt can be refunded.
            logger.error("Kubernetes in-cluster credentials are not available")
            return "refused"
        try:
            # Raw reply: a 2xx whose body fails to deserialize still means the Job was created.
            response = api.create_namespaced_job(
                namespace=self.namespace,
                body=body,
                _request_timeout=REQUEST_TIMEOUT_S,
                _preload_content=False,
            )
        except ApiException as exc:
            if exc.status == 409:
                if _already_exists(exc, body["metadata"]["name"]):
                    return "confirmed"
                logger.warning("Kubernetes Job create is unconfirmed (HTTP 409 for another object)")
                return "uncertain"
            if exc.status in REFUSED_STATUSES:
                logger.error("Kubernetes refused a Job (HTTP %s)", exc.status)
                return "refused"
            logger.warning("Kubernetes Job create is unconfirmed (HTTP %s)", exc.status)
            return "uncertain"
        except ValidationError:
            # The SDK checks the body against V1Job before sending, so nothing reached the cluster.
            logger.error("Kubernetes Job body does not match V1Job")
            return "refused"
        except (ConfigException, HTTPError, OSError) as exc:
            logger.warning("Kubernetes Job create is unconfirmed (%s)", type(exc).__name__)
            return "uncertain"
        # Close the unread reply instead of draining it, then give the pool slot back.
        response.close()
        response.release_conn()
        return "confirmed"


def _already_exists(exc: ApiException, name: str) -> bool:
    """True only for an AlreadyExists Status naming this attempt's Job."""
    try:
        status = json.loads(exc.body or "")
    except (TypeError, ValueError):
        return False
    details = status.get("details") if isinstance(status, dict) else None
    return (
        status.get("reason") == "AlreadyExists"
        and isinstance(details, dict)
        and details.get("name") == name
        and details.get("kind") in (None, "jobs")
    )
