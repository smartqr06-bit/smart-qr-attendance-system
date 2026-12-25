# Patch Notes

## Pylance fixes

- Student OTP login now checks that the pending student ID exists and can be converted to an integer before querying the database or creating a session. It uses the verified database row ID for login.
- QR image output now calls `image.save(buffer, "PNG")` using the QR image library's positional `kind` argument instead of the unsupported `format=` keyword.

## Updating an existing local project

Replace only `app.py` with the version in this archive if you need to preserve your local `.env` and database. Do not replace or delete your `.env`, database folder, or existing database file.

## Local OTP and first-run reliability updates

- Added an in-memory, localhost-only development mailbox for OTP testing when SMTP is not configured. This is a local testing substitute; real external email delivery still requires SMTP authorization.
- Preserved hashed OTP storage in SQLite; the local test mailbox does not store OTPs in the database or application logs. New OTPs replace old local mailbox entries for the same recipient and purpose.
- Generated a persistent random local signing key automatically when `SECRET_KEY` is not provided. The key file is ignored by Git.
- Expanded additive migrations for admin, subject, class, session, college settings, OTP, pending registration, and rate-limit tables.
- Added `self_test.py`, which exercises a temporary database and does not modify the user's real attendance database. `INSTALL_AND_RUN.bat` runs these tests before starting Flask.
