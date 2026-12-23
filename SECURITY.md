# Data and security

This repository contains only made-up data. Selected files were copied from the private app;
its Git history was never imported.

- Every player is invented and every address is under `example.com`. A test checks this.
- There is no code that sends email. The email page shows a preview in a sandboxed frame.
- The PIN `demo-only` and the sample session key are public on purpose.
- Databases, backups, `.env` files, private configuration and mailing lists are ignored by Git.

In the browser demo, the app runs on the visitor's device. What they type is kept in that
browser and is not sent to a server.

`python app.py` listens on this computer only. Before hosting it for others, set your own
`SECRET_KEY`, `ADMIN_PIN` and `PLAYER_ADD_PIN`.
