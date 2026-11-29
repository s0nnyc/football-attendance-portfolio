# Portfolio data and security

This edition has a new Git history. Only selected source files were copied into
an empty directory; no original `.git` directory or historical objects were imported.

Included configuration contains public demo values. Fixtures contain only numbered
fictional players with addresses under `example.com`. SQLite databases, backups,
virtual environments, personal `.env` files, private PHP configs, and mailing lists
are ignored by Git and are not part of a source archive.

The SMTP transport and operational PHP senders are absent. The admin email workflow
renders an authenticated, uncached preview with a sandboxed HTML frame. It has no
delivery transport, including when SMTP variables are present in the environment.
Legacy email action names redirect to this preview. The private automation endpoint
and deployment-specific service worker are absent as well.

The original repository may still contain an exposed SMTP credential and personal
data in its history. Creating this edition does not remove that history or revoke
the credential. The account owner must rotate or revoke the original credential
with the mail provider if it is still in use. Its validity was not tested, and no
provider account was changed while preparing this snapshot.

Use only this edition or its source ZIP when sharing the portfolio. If you add
configuration or data later, inspect the staged files before committing. The
visible demo PIN and sample session key are public; use this edition locally.
