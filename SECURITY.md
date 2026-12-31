# Security

## Reporting a problem

Use GitHub's private reporting: the repository's **Security** tab, then **Report a vulnerability**.
Please don't open a public issue. This is a small project kept up in spare time, so there is no
guaranteed response time. Only the latest version gets fixes.

**Never paste an API key, a `.env` file or private code** into a report, an issue or a log. If a key
has been exposed, revoke it at the provider first.

## What to know before running it

- Cleaning a project **runs that project's code**: its tests, and small calls to its functions. For
  code you don't trust, use `--untrusted`, which allows only the Docker sandbox with no network
  once the project's packages are installed.
- `--sandbox none` runs the project's code as you, with your files and network. The LLM key is
  removed from its environment, but a hostile project could still read files such as `.env`.
- With an LLM configured, parts of the project's code are sent to that endpoint. Text that looks like
  a secret is masked first; pattern matching can miss one. `--no-llm` sends nothing.
- Studio listens on 127.0.0.1 only and has no login. Don't expose it to a network.
