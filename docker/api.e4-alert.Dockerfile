# The fixed E4 K3 API image is already available locally. Copying the audited
# candidate source keeps this isolated build offline and preserves its lockfile.
FROM pt2-k3/api:9343c16fefef096098c5d96d6038e04ffb7e3eb9
COPY api/ /app/api/
