# Grader image: grade API (9090). Oracle files and secrets are mounted at runtime.
FROM rust:1-slim-bookworm AS build
WORKDIR /src
COPY sim/ sim/
RUN cd sim && cargo build --release --locked -p server

FROM debian:bookworm-slim
RUN useradd --system --uid 10002 grader
COPY --from=build /src/sim/target/release/pizzalab-sim /usr/local/bin/pizzalab-sim
COPY data/dev/manifest.json /data/dev/manifest.json
COPY data/dev/oracle.jsonl /data/dev/oracle.jsonl
USER grader
EXPOSE 9090
ENTRYPOINT ["pizzalab-sim"]
CMD ["grader", "--split", "dev=/data/dev/manifest.json", "--oracle", "/data/dev/oracle.jsonl", "--addr", "0.0.0.0:9090", "--sim-internal", "http://sim:9091"]
