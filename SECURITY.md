# Security policy

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use GitHub's private
vulnerability reporting for this repository (Security tab -> "Report a vulnerability"),
or write to the maintainer at manfred.kaiser@ssh-mitm.at.

Include the version, the transport (stdio or HTTP), the token scope, and a minimal
reproduction. You will get an answer within a week.

## Supported versions

Security fixes go into the latest release only. There are no maintenance branches.

## Scope

An MCP server gives an agent (and whoever steers it) access to files and, at higher
levels, to commands. In scope: reading or writing outside the allowed project roots
(links, `..`, secret files, `.git`), a command running outside the sandbox or with
network access, a token or other secret leaking into a result, a log or a file, a web
page reaching the HTTP endpoint (DNS rebinding, missing Origin or Host checks), a token
used beyond its scope or after revocation or expiry, unbounded memory, time or output
from a single call.

Not in scope: what an agent does with the access it was granted on purpose, and the
behaviour of the language servers and checking tools the server starts.
