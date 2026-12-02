ARG WORKER_IMAGE=trustmerge-ms4-pilot-base:local
FROM ${WORKER_IMAGE}
COPY data/raw/madi/SOURCE.md /data/raw/madi/SOURCE.md
COPY containers/worker/tests/fixtures/baseline_small /fixtures/baseline_small
COPY containers/worker/tests/fixtures/upload_small_spec.json /fixtures/upload_small_spec.json
COPY infra/cloud-run/pilot/one-company.csv /fixtures/upload_small.csv
COPY ["data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json", "data/raw/madi/use cases/companies/base/input/schemamatching/CLDR_Country_Taxonomy.csv", "data/raw/madi/use cases/companies/base/input/schemamatching/GICS_Industry_Taxonomy.csv", "/data/raw/madi/use cases/companies/base/input/schemamatching/"]
COPY infra/cloud-run/pilot/run.py /app/pilot.py
ENTRYPOINT ["python", "/app/pilot.py"]
CMD []
