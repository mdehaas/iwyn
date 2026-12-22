# Contributing to IWYN

Thanks for wanting to help. Bug reports, ideas and pull requests are all welcome.

## Reporting a bug or asking for a feature

Open an [issue](https://github.com/mdehaas/iwyn/issues/new/choose) and pick **Bug report** or **Feature request**. For a bug, mention the version from the dashboard footer and add the relevant lines of `docker compose logs`.

Leave out anything private: your webhook URL, your public IP address, and MAC addresses or hostnames you do not want to share.

## Making a change

1. Fork the repository and create a branch from `main`.
2. Make your change. For something larger than a small fix, open an issue first so we can agree on the approach.
3. Build the image and run the tests (see below).
4. Open a pull request against `main` and fill in the template.

### Building and testing

IWYN runs in a container. The tests are not part of the image: they run in it with your source folder mounted, the same way GitHub Actions runs them:

```sh
docker build -t iwyn:dev .
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/src:ro" -w /src \
  --entrypoint python3 iwyn:dev -m unittest discover -s tests
```

To try your build on your own network, copy `docker-compose.override.yml.example` to `docker-compose.override.yml`, set your interfaces and run `docker compose up -d --build`. The dashboard is on port 5000.

For changes to the dashboard, check it in a browser in light and dark mode and on a phone-sized screen.

### Screenshots

The screenshots in `docs/screenshots` show made-up data. When the dashboard looks different after a change, take them again:

```sh
tools/screenshots/take.sh               # uses mdehaas/iwyn:latest
tools/screenshots/take.sh iwyn:dev      # or your own build
```

The script runs the dashboard from your source tree inside the image, fills a new database with the data from `tools/screenshots/mock_data.py`, and takes the screenshots with Firefox in the `jlesage/firefox` image. Both containers run on a Docker network without internet access. Look at the results before you commit them.

## Guidelines

- **Keep it small.** The dashboard is a single file (`templates/dashboard.html`) in plain HTML, CSS and JavaScript, without libraries or a build step. Please keep it that way.
- **Treat network data as untrusted.** Hostnames and other values come from the network: add them to the page as text (the `h()` helper), never through `innerHTML`.
- **Timestamps** in the database are UTC; the dashboard converts them to local time.
- **Database changes** go in `common.py`, which creates and upgrades the tables. Existing databases must keep working.
- **Privacy:** never store or log the public IP address, and never print the webhook URL.
- **Dependencies** must be compatible with the GPL-3.0-or-later license.
- **Line endings:** some files use CRLF. Keep the line endings a file already has.
- **Tests:** add or update tests in `tests/` for behaviour you change, where that is possible.
- **Version:** leave `VERSION` in `common.py` alone. It is raised when a release is made.

## License

IWYN is licensed under the [GNU General Public License v3.0 or later](LICENSE). By submitting a contribution, you agree that it is licensed under the same terms.
