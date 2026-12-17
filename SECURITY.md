# Security policy

## Reporting a vulnerability

Email **security@beyonders.studio**. Please don't open a public issue.

Include:

- a description of the problem
- steps to reproduce it
- what it could affect
- a suggested fix, if you have one

We will:

- acknowledge your report within 48 hours
- give you an estimated timeline for a fix
- tell you when it's resolved
- credit you in the release notes, unless you'd rather stay anonymous

Published advisories are [on GitHub](https://github.com/beyonders-studio/initiative/security/advisories).

This address is for the Initiative software. A problem with one particular server, such as a misconfiguration or an account somebody else got into, goes to whoever runs it: use **Report a security problem** in the app, or the address in the server's `/.well-known/security.txt`. If you run a server and receive a report about the software, forward it here.

### Scope

- the API (`backend/`)
- the web app, and the phone and desktop apps built from it (`frontend/`)
- the Docker configuration and deployment scripts
- the GitHub Actions workflows

Vulnerabilities in third-party dependencies are out of scope, but a heads-up about a vulnerable dependency is welcome.

Test against a server you run. Testing a server you don't own or administer needs its owner's permission.

### Supported versions

Initiative hasn't reached 1.0 yet, so fixes go into the latest release only. Run that one.

## How access works

The database decides who can see what, on every request, and the application asks the same functions it does.

- **Each community has its own PostgreSQL schema.** A request switches into the role of one community and can't name a table in another's.
- **Four gates inside it:** community, initiative, initiative role, and each item's sharing. Row-level security enforces the last three. Somebody outside an initiative gets a 404 for what's in it.
- **Two overrides:** a community's admins, in their own community, and an access grant, which lets platform staff reach one community for a limited time and is recorded.
- **Four database logins**, each holding only what its job needs. The one that serves requests is always held to row-level security.
- **No superuser.** The server refuses to start if its provisioning login is a superuser or can bypass row-level security.

[How your data is kept separate](https://beyonders-studio.github.io/initiative/en/security/how-your-data-is-kept-separate/) has the detail, with sign-in, sessions and encryption. [Answers for an IT review](https://beyonders-studio.github.io/initiative/en/security/it-review/) covers Initiative Cloud.

When you contribute, treat any path that lets somebody reach data outside their access as a security problem, not an ordinary bug.
