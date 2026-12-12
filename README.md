# Seated: movie ticket booking

Stack: Flask, SQLite (via Python's built-in sqlite3), HTML, CSS, vanilla JavaScript. No ORM or external DB driver needed to run locally.

## Pages
- `/` movies, `/movie/<id>` showtimes, `/show/<id>` seat map
- `/login`, `/register`, `/logout`
- `/dashboard` your bookings (feature: dashboard)
- `/pay/<booking_id>` payment (feature: payment)
- cancel button on dashboard/admin (feature: cancellation)
- `/profile` edit details and change password
- `/settings` notification preference and delete account
- `/admin` movies, shows, bookings, revenue (admin only)

## Security
- Passwords hashed with PBKDF2-SHA256 (260,000 iterations), never stored in plain text.
- Password policy: 8+ characters, upper, lower, digit, special character.
- Account lockout: 5 failed logins locks the account for 15 minutes.
- CSRF token required on every form (session-bound, checked on every POST).
- HttpOnly, SameSite=Lax session cookies.
- Seat double-booking is blocked at the database level with a UNIQUE(show_id, label) constraint.

## Run locally
    pip install -r requirements.txt
    python app.py        # http://127.0.0.1:5000

Admin login: admin@seated.com / Admin@1234 (set ADMIN_PASSWORD env var before first run to change it).
The database file `seated.db` is created automatically on first run; delete it to reset all data.

## Deploy on Render (free tier)
1. Push this folder to GitHub.
2. Create a Render Web Service from the repo. Build: `pip install -r requirements.txt`. Start: `gunicorn app:app`.
3. Add environment variables: `SECRET_KEY` (long random string) and `ADMIN_PASSWORD`.
4. Important: Render's free web services have an ephemeral filesystem, so the SQLite file is wiped on every redeploy or spin-down. For anything beyond a demo, point `DB_PATH` at a persistent disk (Render paid plans) or swap `database.py` for a hosted Postgres connection.

## New in this version
- **Logo:** the ticket logo image is used as the site logo and favicon (`static/logo.png`).
- **Wishlist:** logged-in users can tap the heart on any poster or movie page. `/wishlist` lists saved movies.
- **Admin image uploads:** the admin "Add movie" form accepts a real poster image (PNG/JPG/WEBP/GIF, 6MB max) instead of an emoji. Movies without an uploaded poster show a placeholder icon. Deleting a movie also deletes its poster file.
- **Trailers:** admins can paste a YouTube link; it's embedded on the movie page automatically (supports both youtube.com/watch and youtu.be links).
- **Search:** the nav search bar filters movies by title or genre.
- **Now showing vs. Coming soon:** movies with a future `release_date` appear in a separate "Coming soon" row with a release-date chip; everything else with upcoming shows appears under "Now showing".
- **Responsive design:** poster grid, movie hero, and nav (collapsible search + hamburger menu) all adapt down to small phone widths.

## Latest upgrade: scheduling, dashboard, payment, responsiveness
- **Datewise scheduling:** the movie page now has a horizontal date strip (next 14 days with upcoming shows). Pick a date to see that day's showtimes grouped by theatre, instead of one long flat list.
- **Dashboard:** stat chips (Upcoming count, Total spent, Wishlist count), an Upcoming / Past & cancelled tab split, and a "days away" countdown on each upcoming ticket.
- **Payment:** Card and UPI tabs, a proper order summary with a tickets/convenience-fee/total breakdown, stronger validation (expiry-date check, UPI format check), and a dedicated confirmation/receipt page after payment with a printable ticket.
- **Responsiveness:** added a wide-desktop layout (bigger poster grid, wider search bar), a tablet layout for the payment page and ticket rows, and mobile refinements (44px minimum touch targets, single-column stat cards, stacked confirmation buttons, no more horizontal scrollbar).

New booking columns: `subtotal`, `fee`, `payment_method`. Delete `seated.db` to pick these up on a database created before this upgrade.

## Latest upgrade: movie management, browsing, and an overlay bug fix
- **Edit movies:** admin can now update any movie's title, genre, duration, description, trailer and release date, and separately replace or remove its poster, without deleting and re-adding it. New route: `/admin/movie/<id>/edit`.
- **Admin movie list split:** the admin page now separates "Currently screening" from "Upcoming releases" so it's clear at a glance which movies have showtimes and which are still pending their release.
- **Datewise range browsing:** the movie page's date strip now pages through a week at a time (Earlier / Later) instead of being capped at a fixed 14-day window, so screenings further out are reachable.
- **New `/movies` page:** a dedicated catalog for users, separate from the homepage, with genre filtering and search, and status badges (Now showing / Coming DATE / Booking closed). Linked from the nav for everyone, logged in or not.
- **Fixed a real overlay bug:** the "Coming soon" release-date badge was absolutely positioned against the whole poster card, so on cards with longer titles it could overlap the title text underneath the poster image. It's now scoped to the poster image itself, so it never overlaps the text below. Also added `z-index` layering to the wishlist heart and badge so they stack predictably instead of relying on source order.

## Latest upgrade: three account types (customer, theater partner, admin)
Seated now has three distinct roles instead of a simple admin/customer split:

- **Customer (`role='user'`):** books tickets, wishlists movies, has a personal dashboard. Unchanged from before.
- **Theater partner (`role='theater'`):** a new self-service role. Signs up, registers their theater (name, city, address, screen count), and waits for admin approval. Once approved, they get their own dashboard to add/remove showtimes for existing movies in the catalog, see their venue's revenue and bookings, and cancel bookings for their own showtimes.
- **Admin (`role='admin'`):** no longer has customer-like features at all — no wishlist, no personal booking dashboard, and the routes are blocked server-side (not just hidden in the nav) if typed directly. Admin's job is purely platform management: movies, shows, all bookings, **approving or suspending theater partners**, and **removing customer accounts**.

Blocked-by-role routes redirect rather than error: an admin or theater account hitting `/dashboard`, `/wishlist`, or trying to book a ticket is redirected to their own dashboard with an explanatory message, instead of seeing a 403 or being silently allowed through.

New routes: `/theater/setup`, `/theater/dashboard`, `/theater/show` (add), `/theater/show/<id>/delete`, `/admin/theater/<id>/approve|reject`, `/admin/user/<id>/delete`.

**Schema change:** `users.is_admin` (integer) was replaced with `users.role` (text: `user`/`theater`/`admin`), and a new `theaters` table was added; `shows` gained a nullable `theater_id` column linking a showtime to the partner who created it (admin-added shows keep this `NULL` and stay free-text, exactly as before). **Delete `seated.db` before running this version** — the old schema won't have these columns.
