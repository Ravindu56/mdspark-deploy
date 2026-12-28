# NFSv4 server in user space for the stacks. It needs no NFS server on the host.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
# The base image is pinned. Package versions are not, because Debian's mirrors drop old ones.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /run/ganesha /var/lib/nfs/ganesha
COPY ganesha.conf.in /etc/ganesha/ganesha.conf.in
COPY entrypoint.sh /usr/local/bin/entrypoint
EXPOSE 2049
HEALTHCHECK --interval=2s --timeout=2s --start-period=30s --retries=15 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/${NFS_BIND:-127.0.0.1}/${NFS_PORT:-2049}"]
ENTRYPOINT ["entrypoint"]
