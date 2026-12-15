"""Kubernetes Job dispatch: template checks, the Job body, response mapping and dispatcher selection."""

import copy
import io
import json
import logging
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from urllib3 import HTTPResponse, PoolManager
from urllib3.exceptions import MaxRetryError, NewConnectionError, ReadTimeoutError, SSLError

from trustmerge_api.config import load_settings
from trustmerge_api.jobs.k8s_dispatch import KubernetesDispatcher, build_job, load_job_template

JOB_ID = "0123456789abcdef"
NS = "ms4-jobs"
RENDERED = Path(__file__).resolve().parents[1] / "fixtures" / "k8s" / "worker-job.json"


def _template() -> dict:
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "", "labels": {"app": "ms4-worker"}},
        "spec": {
            "backoffLimit": 0,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [
                        {"name": "worker", "image": "worker:1", "env": [{"name": "TM_MODE", "value": "x"}]}
                    ],
                }
            },
        },
    }


def _write(tmp_path, body) -> str:
    path = tmp_path / "job.json"
    path.write_text(json.dumps(body))
    return str(path)


def test_a_valid_template_loads(tmp_path):
    assert load_job_template(_write(tmp_path, _template()), NS) == _template()
    one = _template()
    one["spec"].update(parallelism=1, completions=1)
    assert load_job_template(_write(tmp_path, one), NS) == one


@pytest.mark.parametrize("namespace", [None, "", NS])
def test_the_template_namespace_may_be_omitted_or_match(tmp_path, namespace):
    body = _template()
    if namespace is not None:
        body["metadata"]["namespace"] = namespace
    assert load_job_template(_write(tmp_path, body), NS) == body


@pytest.mark.parametrize("namespace", ["default", "ms4-jobs-2", ["ms4-jobs"]])
def test_a_template_for_another_namespace_is_refused(tmp_path, namespace):
    body = _template()
    body["metadata"]["namespace"] = namespace
    with pytest.raises(ValueError, match=r"metadata\.namespace must be unset or ms4-jobs"):
        load_job_template(_write(tmp_path, body), NS)


def test_the_rendered_worker_template_loads_and_builds_a_valid_job():
    """The fixture is infra/gke/apps workerJobTemplate rendered with the admission sample's values."""
    template = load_job_template(RENDERED, NS)
    spec = template["spec"]
    assert (spec["backoffLimit"], spec["parallelism"], spec["completions"]) == (0, 1, 1)
    assert spec["ttlSecondsAfterFinished"] == 3600
    assert spec["template"]["spec"]["restartPolicy"] == "Never"
    job = client.V1Job.model_validate(build_job(template, JOB_ID, 2))
    assert job.metadata.name == f"ms4-{JOB_ID}-2"
    assert job.spec.backoff_limit == 0 and job.spec.ttl_seconds_after_finished == 3600
    last = job.spec.template.spec.containers[0].env[-1]
    assert (last.name, last.value) == ("TM_CLOUD_JOB_ID", JOB_ID)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.update(kind="Pod"), "batch/v1 Job"),
        (lambda t: t.update(apiVersion="batch/v1beta1"), "batch/v1 Job"),
        (lambda t: t["metadata"].update(name="fixed"), "metadata.name"),
        (
            lambda t: t["spec"]["template"]["spec"]["containers"].append({"name": "b"}),
            "exactly one container",
        ),
        (lambda t: t["spec"]["template"]["spec"].pop("containers"), "exactly one container"),
        (
            lambda t: t["spec"]["template"]["spec"]["containers"][0]["env"].append(
                {"name": "TM_CLOUD_JOB_ID", "value": "x"}
            ),
            "TM_CLOUD_JOB_ID",
        ),
        (lambda t: t.pop("spec"), "spec.template.spec"),
        (lambda t: t["spec"].pop("template"), "spec.template.spec"),
        (lambda t: t["spec"]["template"].pop("spec"), "spec.template.spec"),
        (lambda t: t["spec"].update(template=[]), "spec.template.spec"),
        (lambda t: t["spec"].pop("backoffLimit"), "backoffLimit"),
        (lambda t: t["spec"].update(backoffLimit=1), "backoffLimit"),
        (lambda t: t["spec"].update(backoffLimit=False), "backoffLimit"),
        (lambda t: t["spec"].update(backoffLimit="0"), "backoffLimit"),
        (lambda t: t["spec"].update(backoffLimit=0.0), "backoffLimit"),
        (lambda t: t["spec"].update(backoffLimit=None), "backoffLimit"),
        (lambda t: t["spec"]["template"]["spec"].pop("restartPolicy"), "restartPolicy"),
        (lambda t: t["spec"]["template"]["spec"].update(restartPolicy="OnFailure"), "restartPolicy"),
        (lambda t: t["spec"].update(parallelism=2), "parallelism"),
        (lambda t: t["spec"].update(parallelism=True), "parallelism"),
        (lambda t: t["spec"].update(parallelism=None), "parallelism"),
        (lambda t: t["spec"].update(completions=2), "completions"),
        (lambda t: t["spec"].update(completions="1"), "completions"),
        # Shapes the SDK's V1Job model rejects before any request is sent.
        (lambda t: t["spec"].update(bogus=1), r"not a valid V1Job \(spec\.bogus\)"),
        (lambda t: t["spec"].update(activeDeadlineSeconds="900"), "spec.activeDeadlineSeconds"),
        (
            lambda t: t["spec"]["template"]["spec"]["containers"][0].pop("name"),
            r"spec\.template\.spec\.containers\.0\.name",
        ),
        (
            lambda t: t["spec"]["template"]["spec"]["containers"][0].update(
                resources={"requests": {"cpu": 3}}
            ),
            "containers.0.resources.requests.cpu",
        ),
        (
            lambda t: t["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "N", "value": 1}),
            "containers.0.env.1.value",
        ),
        (lambda t: t["metadata"].update(labels={"a": 1}), "metadata.labels.a"),
    ],
)
def test_a_bad_template_is_refused(tmp_path, change, message):
    body = _template()
    change(body)
    with pytest.raises(ValueError, match=message):
        load_job_template(_write(tmp_path, body), NS)


def test_a_missing_or_unparsable_template_is_refused(tmp_path):
    with pytest.raises(ValueError, match="not a readable JSON file"):
        load_job_template(tmp_path / "absent.json", NS)
    (tmp_path / "bad.json").write_text("{")
    with pytest.raises(ValueError, match="not a readable JSON file"):
        load_job_template(tmp_path / "bad.json", NS)
    with pytest.raises(ValueError, match="one JSON object"):
        load_job_template(_write(tmp_path, [_template()]), NS)


def test_the_job_is_named_labelled_and_given_the_job_id():
    template = _template()
    original = copy.deepcopy(template)
    first = build_job(template, JOB_ID, 1)
    second = build_job(template, JOB_ID, 2)
    assert first["metadata"]["name"] == f"ms4-{JOB_ID}-1"
    assert second["metadata"]["name"] == f"ms4-{JOB_ID}-2"
    assert first["metadata"]["labels"] == {"app": "ms4-worker", "trustmerge.dev/job-id": JOB_ID}
    assert first["spec"]["template"]["spec"]["containers"][0]["env"] == [
        {"name": "TM_MODE", "value": "x"},
        {"name": "TM_CLOUD_JOB_ID", "value": JOB_ID},
    ]
    assert second["spec"]["template"]["spec"]["containers"][0]["env"][-1]["value"] == JOB_ID
    assert template == original  # each call works on its own copy
    assert first["spec"]["backoffLimit"] == 0


def test_a_job_id_that_is_not_a_kubernetes_name_is_refused():
    with pytest.raises(ValueError, match="Kubernetes name"):
        build_job(_template(), "Bad_ID", 1)


def _dispatcher(side_effect=None):
    api = Mock(spec=client.BatchV1Api)
    api.create_namespaced_job.side_effect = side_effect
    return KubernetesDispatcher(_template(), "ms4-jobs", api=api), api


def test_a_created_job_is_confirmed():
    dispatcher, api = _dispatcher()
    assert dispatcher.dispatch(JOB_ID, 3) == "confirmed"
    kwargs = api.create_namespaced_job.call_args.kwargs
    assert kwargs["namespace"] == "ms4-jobs"
    assert kwargs["body"]["metadata"]["name"] == f"ms4-{JOB_ID}-3"
    assert kwargs["_request_timeout"] == 15
    assert kwargs["_preload_content"] is False
    reply = api.create_namespaced_job.return_value
    assert reply.method_calls == [call.close(), call.release_conn()]  # closed, never read or drained
    assert dispatcher.template == _template()


class _CountingBody(io.BytesIO):
    reads = 0

    def read(self, *args):
        self.reads += 1
        return super().read(*args)


def test_an_unread_reply_is_closed_before_its_connection_is_released():
    pool, connection = Mock(), Mock()
    body = _CountingBody(b'{"kind": "Job"}' + b" " * 1_000_000)
    reply = HTTPResponse(
        body=body, status=201, preload_content=False, pool=pool, connection=connection, decode_content=False
    )
    with client.ApiClient(_wire_configuration()) as api_client:
        dispatcher = KubernetesDispatcher(_template(), "ms4-jobs", api=client.BatchV1Api(api_client))
        with patch.object(PoolManager, "request", autospec=True, return_value=reply):
            assert dispatcher.dispatch(JOB_ID, 1) == "confirmed"
    assert body.reads == 0 and body.closed
    connection.close.assert_called_once()
    pool._put_conn.assert_called_once_with(connection)  # the pool slot comes back
    assert reply.connection is None


def test_a_body_the_sdk_rejects_is_refused_before_any_request():
    template = _template()
    template["spec"]["backoffLimit"] = "abc"  # skips load_job_template, as a stale in-memory copy would
    with client.ApiClient(_wire_configuration()) as api_client:
        dispatcher = KubernetesDispatcher(template, "ms4-jobs", api=client.BatchV1Api(api_client))
        with patch.object(PoolManager, "request", autospec=True) as request:
            assert dispatcher.dispatch(JOB_ID, 1) == "refused"
        request.assert_not_called()


def _conflict(name, reason="AlreadyExists", kind="jobs"):
    body = {"kind": "Status", "reason": reason, "details": {"name": name, "group": "batch", "kind": kind}}
    return ApiException(status=409, reason="Conflict", body=json.dumps(body))


@pytest.mark.parametrize(
    ("failure", "outcome"),
    [
        (_conflict(f"ms4-{JOB_ID}-1"), "confirmed"),
        (_conflict(f"ms4-{JOB_ID}-2"), "uncertain"),  # another attempt's Job is no confirmation
        (_conflict(f"ms4-{JOB_ID}-1", reason="Conflict"), "uncertain"),
        (_conflict(f"ms4-{JOB_ID}-1", kind="pods"), "uncertain"),
        (ApiException(status=409, reason="Conflict"), "uncertain"),
        (ApiException(status=409, reason="Conflict", body="not json"), "uncertain"),
        (ApiException(status=400, reason="BadRequest"), "refused"),
        (ApiException(status=403, reason="Forbidden"), "refused"),
        (ApiException(status=404, reason="NotFound"), "refused"),
        (ApiException(status=422, reason="Invalid"), "refused"),
        (ApiException(status=429, reason="TooManyRequests"), "refused"),
        (ApiException(status=401, reason="Unauthorized"), "uncertain"),
        (ApiException(status=500, reason="InternalError"), "uncertain"),
        (ApiException(status=503, reason="Unavailable"), "uncertain"),
        (ApiException(status=0, reason="SSLError\ncertificate verify failed"), "uncertain"),
        (SSLError("certificate verify failed"), "uncertain"),
        (ReadTimeoutError(None, "/apis", "read timed out"), "uncertain"),
        (MaxRetryError(None, "/apis", NewConnectionError(None, "refused")), "uncertain"),
        (TimeoutError("timed out"), "uncertain"),
    ],
)
def test_each_reply_maps_to_one_outcome(failure, outcome):
    dispatcher, api = _dispatcher(failure)
    assert dispatcher.dispatch(JOB_ID, 1) == outcome
    assert api.create_namespaced_job.call_count == 1  # never retried here


def test_the_api_starts_without_loading_the_kubernetes_sdk():
    code = (
        "import sys, trustmerge_api.main; sys.exit(any(m.split('.')[0] == 'kubernetes' for m in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_the_in_cluster_client_is_made_once_without_retries(monkeypatch):
    loaded = []
    monkeypatch.setattr(config, "load_incluster_config", lambda client_configuration: loaded.append(1))
    dispatcher = KubernetesDispatcher(_template(), "ms4-jobs")
    api = dispatcher.api()
    assert isinstance(api, client.BatchV1Api)
    assert api.api_client.configuration.retries == 0
    assert dispatcher.api() is api and loaded == [1]


def test_missing_in_cluster_credentials_refuse_without_a_request(monkeypatch):
    def no_cluster(client_configuration):
        raise config.ConfigException("Service host/port is not set.")

    monkeypatch.setattr(config, "load_incluster_config", no_cluster)
    assert KubernetesDispatcher(_template(), "ms4-jobs").dispatch(JOB_ID, 1) == "refused"


def _wire_configuration():
    configuration = client.Configuration(host="https://k8s.invalid")
    configuration.proxy = None
    configuration.retries = 0
    configuration.api_key["BearerToken"] = "dummy-token"
    configuration.api_key_prefix["BearerToken"] = "Bearer"
    return configuration


def _status(reason, name):
    return {"kind": "Status", "reason": reason, "details": {"name": name, "group": "batch", "kind": "jobs"}}


@pytest.mark.parametrize(
    ("status", "body", "outcome"),
    [
        (201, None, "confirmed"),
        (201, {"spec": {"completions": "not-a-number"}}, "confirmed"),  # raw reply is never deserialized
        (409, _status("AlreadyExists", f"ms4-{JOB_ID}-1"), "confirmed"),
        (409, _status("AlreadyExists", f"ms4-{JOB_ID}-2"), "uncertain"),
        (403, {"kind": "Status"}, "refused"),
        (422, {"kind": "Status"}, "refused"),
        (429, {"kind": "Status"}, "refused"),
        (401, {"kind": "Status"}, "uncertain"),
        (500, {"kind": "Status"}, "uncertain"),
        (None, ReadTimeoutError(None, "/apis", "read timed out"), "uncertain"),
        (None, SSLError("certificate verify failed"), "uncertain"),
    ],
)
def test_real_batch_client_at_the_urllib3_boundary(status, body, outcome):
    template = _template()
    configuration = _wire_configuration()
    with client.ApiClient(configuration) as api_client:
        dispatcher = KubernetesDispatcher(template, "ms4-jobs", api=client.BatchV1Api(api_client))
        if status is None:
            reply = {"side_effect": body}
        else:
            body = build_job(template, JOB_ID, 1) if body is None else body
            reply = {
                "return_value": HTTPResponse(
                    status=status,
                    body=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                )
            }
        with patch.object(PoolManager, "request", autospec=True, **reply) as request:
            assert dispatcher.dispatch(JOB_ID, 1) == outcome
        request.assert_called_once()
        pool, method, url = request.call_args.args
        kwargs = request.call_args.kwargs
        assert method == "POST"
        assert url == "https://k8s.invalid/apis/batch/v1/namespaces/ms4-jobs/jobs"
        assert json.loads(kwargs["body"]) == build_job(template, JOB_ID, 1)
        assert kwargs["headers"]["authorization"] == "Bearer dummy-token"
        assert pool.connection_pool_kw["retries"].total == 0
        assert kwargs["timeout"].total == 15


def test_token_refresh_failure_is_uncertain():
    def fail_refresh(configuration):
        raise config.ConfigException("Token refresh failed")

    configuration = _wire_configuration()
    configuration.refresh_api_key_hook = fail_refresh
    with client.ApiClient(configuration) as api_client:
        dispatcher = KubernetesDispatcher(_template(), "ms4-jobs", api=client.BatchV1Api(api_client))
        with patch.object(PoolManager, "request", autospec=True) as request:
            assert dispatcher.dispatch(JOB_ID, 1) == "uncertain"
        request.assert_not_called()


def test_a_dispatch_logs_no_job_body(caplog):
    dispatcher, _ = _dispatcher(ApiException(status=403, reason="Forbidden"))
    with caplog.at_level(logging.INFO, logger="trustmerge.api"):
        dispatcher.dispatch(JOB_ID, 1)
    assert "HTTP 403" in caplog.text and "worker:1" not in caplog.text


# ---------- dispatcher selection in config ----------

CLOUD_ENV = {
    "TM_CLOUD_PROJECT": "demo",
    "TM_CLOUD_BUCKET": "bucket",
    "TM_CLOUD_DATABASE": "trustmerge-ms4-demo",
    "TM_CLOUD_TRUSTED_ORIGINS": "https://jobs.example.org",
    "TM_JOBS_ENABLED": "true",
    "TM_DEMO_ENDS_AT": "2030-01-01T00:00:00Z",
}
RUN_JOB = "projects/demo/locations/us-central1/jobs/run"


@pytest.fixture
def cloud_env(monkeypatch):
    for name in ("TM_CLOUD_JOB_NAME", "TM_K8S_JOB_TEMPLATE", "TM_K8S_JOB_NAMESPACE", "TM_EXTRACT_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    for name, value in CLOUD_ENV.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_a_template_selects_kubernetes(cloud_env):
    cloud_env.setenv("TM_K8S_JOB_TEMPLATE", "/etc/trustmerge/job.json")
    cloud_env.setenv("TM_K8S_JOB_NAMESPACE", "ms4-jobs")
    s = load_settings()
    assert (s.k8s_job_template, s.k8s_job_namespace, s.cloud_job_name) == (
        "/etc/trustmerge/job.json",
        "ms4-jobs",
        "",
    )


def test_a_job_name_alone_selects_cloud_run(cloud_env):
    cloud_env.setenv("TM_CLOUD_JOB_NAME", RUN_JOB)
    s = load_settings()
    assert (s.cloud_job_name, s.k8s_job_template) == (RUN_JOB, "")


def test_both_dispatchers_is_a_config_error(cloud_env):
    cloud_env.setenv("TM_CLOUD_JOB_NAME", RUN_JOB)
    cloud_env.setenv("TM_K8S_JOB_TEMPLATE", "/etc/trustmerge/job.json")
    cloud_env.setenv("TM_K8S_JOB_NAMESPACE", "ms4-jobs")
    with pytest.raises(ValueError, match="not both"):
        load_settings()


@pytest.mark.parametrize("namespace", [None, "", "Not_A_Namespace"])
def test_a_template_needs_a_namespace(cloud_env, namespace):
    cloud_env.setenv("TM_K8S_JOB_TEMPLATE", "/etc/trustmerge/job.json")
    if namespace is not None:
        cloud_env.setenv("TM_K8S_JOB_NAMESPACE", namespace)
    with pytest.raises(ValueError, match="TM_K8S_JOB_NAMESPACE"):
        load_settings()


def test_a_template_needs_the_cloud_backend(cloud_env):
    cloud_env.delenv("TM_CLOUD_PROJECT")
    cloud_env.setenv("TM_K8S_JOB_TEMPLATE", "/etc/trustmerge/job.json")
    cloud_env.setenv("TM_K8S_JOB_NAMESPACE", "ms4-jobs")
    with pytest.raises(ValueError, match="TM_CLOUD_PROJECT"):
        load_settings()


def test_a_namespace_without_a_template_is_refused(cloud_env):
    cloud_env.setenv("TM_CLOUD_JOB_NAME", RUN_JOB)
    cloud_env.setenv("TM_K8S_JOB_NAMESPACE", "ms4-jobs")
    with pytest.raises(ValueError, match="without TM_K8S_JOB_TEMPLATE"):
        load_settings()


def test_neither_dispatcher_is_still_refused(cloud_env):
    with pytest.raises(ValueError, match="cloud backend needs"):
        load_settings()
