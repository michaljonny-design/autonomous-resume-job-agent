# Security review

## Scope

Source review, automated tests, Bandit, dependency audit and Supabase security advisors were used. This is not an independent penetration test. Re-run the checks after dependency or configuration changes.

## Controls

- SQL values are parameterized. Workspace schema identifiers are derived from validated UUIDs and quoted. Authentication is verified server-side with Supabase. Tenant schemas are private and separate from the legacy owner workspace.
- Flask forms use CSRF tokens. Session cookies are HttpOnly, Secure in production and SameSite=Lax. Auth tokens are not stored in browser localStorage. Production must use a strong random session secret.
- Responses set a restrictive content security policy, frame protection, HSTS and no-store. HTML output is escaped. Markdown rendering uses a trusted bundled template and escaped text.
- Login, registration and recovery use a shared database-backed rate limit. Supabase manages password hashing and JWT issuance. TOTP is available for new accounts. The legacy owner password path does not provide MFA.
- Resume imports are size limited and parsed server-side. Keep dependencies updated and use resource limits for untrusted documents. Discovery requests must use the existing destination validation and redirect restrictions.
- Outbound integrations are disabled for new accounts. Do not enable submissions or email without authorized credentials. No webhook receiver is provided; any future receiver must verify signatures.
- Keep secrets out of source control, logs and client bundles. Do not enable permissive CORS or publish production source maps containing sensitive information.

## Deployment checks

Configure Supabase Auth's site URL as `https://job.trademindset.in` and allow `https://job.trademindset.in/auth/callback` as a redirect. Configure a supported custom SMTP provider for public signup confirmation and password recovery. A connected Gmail account in ChatGPT does not supply SMTP credentials to the deployed application. Supabase's default mail service restricts recipients.

The database connection uses a privileged application role. Isolation is enforced by server-side workspace selection and private schemas. Review role grants when adding features. The Pillow advisory CVE-2026-137940 has no published fix in the audited version. It concerns ImageMath integer division, which this application does not use. Track upstream fixes and avoid exposing image math to untrusted input.
