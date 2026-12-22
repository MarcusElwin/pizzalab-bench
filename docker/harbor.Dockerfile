# Images for the Harbor tasks. Two targets:
#   kitchen  the per-trial simulator sidecar (one episode, no internal API)
#   grader   the separate verifier environment (holds the reference plans)
# Neither image contains a split secret: the runner passes it at run time.
# The non-dev reference plans are in the grader image only in sealed form.
#
#   docker build -f docker/harbor.Dockerfile --target kitchen -t pizzalab-kitchen:dev .
#   docker build -f docker/harbor.Dockerfile --target grader  -t pizzalab-harbor-grader:dev .
#
# To reuse a binary built on the host (its glibc must be 2.36 or older):
#   --build-arg BIN=prebuilt --build-context hostbin=sim/target/release
ARG BIN=build

FROM rust:1-slim-bookworm AS build
WORKDIR /src
COPY sim/ sim/
RUN cd sim && cargo build --release --locked -p server && cp target/release/pizzalab-sim /pizzalab-sim

FROM debian:bookworm-slim AS prebuilt
COPY --from=hostbin pizzalab-sim /pizzalab-sim

FROM ${BIN} AS bin

# Manifests hold ids and revisions only. Reference plans stay out of the kitchen.
FROM debian:bookworm-slim AS manifests
COPY data/ /data/
RUN find /data -type f ! -name manifest.json -delete && find /data -type d -empty -delete

FROM debian:bookworm-slim AS kitchen
RUN useradd --system --uid 10001 pizzalab && mkdir -p /state && chown pizzalab /state
COPY --from=bin /pizzalab-sim /usr/local/bin/pizzalab-sim
COPY --from=manifests /data /data
COPY docker/kitchen-entrypoint.sh /usr/local/bin/kitchen-entrypoint
USER pizzalab
EXPOSE 8080
ENTRYPOINT ["sh", "/usr/local/bin/kitchen-entrypoint"]

FROM debian:bookworm-slim AS grader
COPY --from=bin /pizzalab-sim /usr/local/bin/pizzalab-sim
COPY data/ /data/
RUN rm -rf /data/*/tasks
COPY docker/harbor-test.sh /tests/test.sh
RUN chmod +x /tests/test.sh
CMD ["sleep", "infinity"]
