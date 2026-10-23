# Image de la sandbox E2B (chapitre 6) : Python et DuckDB, rien d'autre.
# Construction : `e2b template build --name autorepair-sandbox --dockerfile sandbox/e2b.Dockerfile`
# Les sandboxes sont créées sans accès Internet : tout doit être installé ici.
FROM e2bdev/base:latest

RUN pip install --no-cache-dir duckdb==2.0.0
