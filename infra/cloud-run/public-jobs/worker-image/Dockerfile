ARG WORKER_IMAGE
FROM ${WORKER_IMAGE}
COPY data/raw/madi/SOURCE.md /data/raw/madi/SOURCE.md
COPY containers/worker/tests/fixtures/baseline_small /fixtures/baseline_small
COPY ["data/raw/madi/use cases/companies/base/input/schemamatching/target_schema.json", "data/raw/madi/use cases/companies/base/input/schemamatching/CLDR_Country_Taxonomy.csv", "data/raw/madi/use cases/companies/base/input/schemamatching/GICS_Industry_Taxonomy.csv", "/data/raw/madi/use cases/companies/base/input/schemamatching/"]
ENV TM_BASELINE_DATA_DIR=/fixtures/baseline_small/data \
    TM_BASELINE_MAPPING=/fixtures/baseline_small/schema_mapping.csv \
    TM_BENCH=/data/raw/madi
COPY infra/cloud-run/public-jobs/worker-image/make_jev_demo.py /tmp/make_jev_demo.py
RUN python /tmp/make_jev_demo.py /app/jev_demo
ENTRYPOINT ["tm-worker"]
CMD ["run-cloud"]
