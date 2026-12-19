# Simulator image: agent API (8080) + internal episode API (9091).
# Split secrets are mounted at runtime from secrets/; none are baked in.
FROM rust:1-slim-bookworm AS build
WORKDIR /src
COPY sim/ sim/
RUN cd sim && cargo build --release --locked -p server

FROM debian:bookworm-slim
RUN useradd --system --uid 10001 pizzalab && mkdir -p /var/log/pizzalab && chown pizzalab /var/log/pizzalab
COPY --from=build /src/sim/target/release/pizzalab-sim /usr/local/bin/pizzalab-sim
COPY data/dev/manifest.json /data/dev/manifest.json
USER pizzalab
EXPOSE 8080 9091
ENTRYPOINT ["pizzalab-sim"]
CMD ["serve", "--split", "dev=/data/dev/manifest.json", "--agent-addr", "0.0.0.0:8080", "--internal-addr", "0.0.0.0:9091", "--log-dir", "/var/log/pizzalab"]
