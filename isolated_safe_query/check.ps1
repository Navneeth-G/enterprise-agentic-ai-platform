# Builds Safe Query and runs every test, the test questions included.
# Ends with an error code if anything fails, so a build pipeline can use it.
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose run --rm tests
exit $LASTEXITCODE
