# Security

The teleprompter runs a small web server on your computer (`127.0.0.1:8766`). It can record the microphone and write files in its folder, so it is designed to answer only its own page:

- it listens on `127.0.0.1` only, never on the network;
- it refuses requests whose `Host` is not `127.0.0.1` or `localhost` (DNS rebinding);
- it refuses requests from other origins or sites (`Origin` and `Sec-Fetch-Site` headers), WebSockets included;
- file names in URLs are checked, and recordings are only ever written inside `rehearsals/`.

## Reporting a vulnerability

Please report security problems privately, through GitHub: **Security** tab → **Report a vulnerability**. Do not open a public issue for them. You should get an answer within a week.
