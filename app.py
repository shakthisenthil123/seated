import os, re, secrets, sqlite3
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlparse, parse_qs
from werkzeug.utils import secure_filename
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, g
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_db, init_app

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", secrets.token_hex(32))
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=6 * 1024 * 1024)
init_app(app)

UPLOAD_DIR = os.path.join(app.static_folder, "uploads", "posters")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "gif"}


def save_poster(file_storage):
    """Save an uploaded poster image and return its static-relative path, or None."""
    if not file_storage or not file_storage.filename:
        return None
    ext = file_storage.filename.rsplit(".", 1)[-1].lower() if "." in file_storage.filename else ""
    if ext not in ALLOWED_EXT:
        return None
    name = f"{secrets.token_hex(8)}.{ext}"
    file_storage.save(os.path.join(UPLOAD_DIR, name))
    return f"uploads/posters/{name}"


def youtube_embed(url):
    """Turn a YouTube watch/share URL into an embeddable URL, or return None."""
    if not url:
        return None
    try:
        p = urlparse(url)
        if "youtu.be" in p.netloc:
            vid = p.path.lstrip("/")
        elif "youtube.com" in p.netloc:
            if p.path == "/watch":
                vid = parse_qs(p.query).get("v", [None])[0]
            elif p.path.startswith("/embed/"):
                vid = p.path.split("/embed/")[-1]
            else:
                vid = None
        else:
            vid = None
        return f"https://www.youtube.com/embed/{vid}" if vid else None
    except Exception:
        return None


app.jinja_env.globals["youtube_embed"] = youtube_embed

HOLD_MINUTES, CANCEL_CUTOFF_HOURS, MAX_ATTEMPTS, LOCK_MINUTES = 10, 2, 5, 15
ROWS, COLS = "ABCDEF", 10
FEE_PCT, FEE_MIN = 0.02, 10
now = lambda: datetime.now()
fmt = lambda dt: dt.strftime("%Y-%m-%d %H:%M:%S")
parse = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M:%S") if s else None


def compute_fee(subtotal):
    return max(FEE_MIN, round(subtotal * FEE_PCT))


# ---------- Security helpers ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def csrf_protect():
    if request.method == "POST":
        if not session.get("csrf") or session.get("csrf") != request.form.get("csrf_token"):
            abort(400, "Bad or missing form token. Please refresh and try again.")


def password_problem(pw):
    if len(pw) < 8:
        return "Password needs at least 8 characters."
    if not re.search(r"[A-Z]", pw):
        return "Password needs an uppercase letter."
    if not re.search(r"[a-z]", pw):
        return "Password needs a lowercase letter."
    if not re.search(r"\d", pw):
        return "Password needs a number."
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>_\-]", pw):
        return "Password needs a special character (like ! or #)."
    return None


def current_user():
    if "uid" not in session:
        return None
    return get_db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()


@app.context_processor
def inject_user():
    return {"user": current_user()}


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not current_user():
            flash("Log in to continue.")
            return redirect(url_for("login"))
        return f(*a, **k)
    return w


def role_home(role):
    return {"admin": "admin_page", "theater": "theater_dashboard"}.get(role, "dashboard")


def customer_required(f):
    """Only role='user' accounts may book tickets, wishlist, or see the customer dashboard."""
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            flash("Log in to continue.")
            return redirect(url_for("login"))
        if u["role"] != "user":
            flash("That's a customer feature. Your account doesn't book tickets here.")
            return redirect(url_for(role_home(u["role"])))
        return f(*a, **k)
    return w


def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u or u["role"] != "admin":
            abort(403)
        return f(*a, **k)
    return w


def theater_required(f):
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            flash("Log in to continue.")
            return redirect(url_for("login"))
        if u["role"] != "theater":
            abort(403)
        return f(*a, **k)
    return w


def release_expired():
    db = get_db()
    cutoff = fmt(now() - timedelta(minutes=HOLD_MINUTES))
    db.execute("DELETE FROM bookings WHERE status='Pending' AND created < ?", (cutoff,))
    db.commit()


def wishlist_ids():
    u = current_user()
    if not u:
        return set()
    rows = get_db().execute("SELECT movie_id FROM wishlist WHERE user_id=?", (u["id"],)).fetchall()
    return {r["movie_id"] for r in rows}


@app.context_processor
def inject_wishlist():
    return {"wishlist_ids": wishlist_ids()}


# ---------- Public pages ----------
def movie_status(db, m, today):
    """Return ('showing', None) | ('upcoming', release_date) | ('archived', None) for a movie row/dict."""
    if m["release_date"] and m["release_date"] > today:
        return "upcoming", m["release_date"]
    has_show = db.execute(
        "SELECT 1 FROM shows WHERE movie_id=? AND show_time>? LIMIT 1", (m["id"], fmt(now()))
    ).fetchone()
    return ("showing", None) if has_show else ("archived", None)


@app.route("/")
def index():
    db, q = get_db(), request.args.get("q", "").strip()
    today = fmt(now())[:10]
    if q:
        like = f"%{q}%"
        movies = db.execute(
            "SELECT * FROM movies WHERE title LIKE ? OR genre LIKE ? ORDER BY title", (like, like)
        ).fetchall()
        return render_template("index.html", search=q, results=movies, now_showing=None, coming_soon=None)
    all_movies = db.execute("SELECT * FROM movies ORDER BY id").fetchall()
    now_showing, coming_soon = [], []
    for m in all_movies:
        if m["release_date"] and m["release_date"] > today:
            coming_soon.append(m)
        else:
            has_show = db.execute(
                "SELECT 1 FROM shows WHERE movie_id=? AND show_time>? LIMIT 1", (m["id"], fmt(now()))
            ).fetchone()
            if has_show:
                now_showing.append(m)
    coming_soon.sort(key=lambda m: m["release_date"] or "")
    return render_template("index.html", search=None, results=None, now_showing=now_showing, coming_soon=coming_soon)


@app.route("/movies")
def movies_page():
    db = get_db()
    genre = request.args.get("genre", "").strip()
    q = request.args.get("q", "").strip()
    today = fmt(now())[:10]
    sql, params = "SELECT * FROM movies WHERE 1=1", []
    if genre:
        sql += " AND genre=?"
        params.append(genre)
    if q:
        sql += " AND (title LIKE ? OR genre LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY title"
    rows = db.execute(sql, params).fetchall()
    movies = []
    for r in rows:
        d = dict(r)
        d["status"], d["badge"] = movie_status(db, r, today)
        movies.append(d)
    genres = [g["genre"] for g in db.execute("SELECT DISTINCT genre FROM movies WHERE genre IS NOT NULL ORDER BY genre")]
    return render_template("movies.html", movies=movies, genres=genres, genre=genre, q=q)


DATE_PAGE_SIZE = 7


@app.route("/movie/<int:mid>")
def movie(mid):
    db = get_db()
    m = db.execute("SELECT * FROM movies WHERE id=?", (mid,)).fetchone() or abort(404)
    today = now()
    date_rows = db.execute(
        "SELECT DISTINCT substr(show_time,1,10) d FROM shows WHERE movie_id=? AND show_time>? ORDER BY d",
        (mid, fmt(today)),
    ).fetchall()
    all_dates = [r["d"] for r in date_rows]
    total_pages = max(1, (len(all_dates) + DATE_PAGE_SIZE - 1) // DATE_PAGE_SIZE)
    try:
        page = int(request.args.get("page", 0))
    except ValueError:
        page = 0
    page = max(0, min(page, total_pages - 1))
    window = all_dates[page * DATE_PAGE_SIZE: page * DATE_PAGE_SIZE + DATE_PAGE_SIZE]
    picked = request.args.get("date")
    if picked not in window:
        picked = window[0] if window else None
    theatres = {}
    if picked:
        rows = db.execute(
            "SELECT * FROM shows WHERE movie_id=? AND substr(show_time,1,10)=? ORDER BY theatre, show_time",
            (mid, picked),
        ).fetchall()
        for r in rows:
            theatres.setdefault(r["theatre"], []).append(dict(r))
    strip = [{"iso": d, "label": datetime.strptime(d, "%Y-%m-%d").strftime("%a %d %b"),
              "is_today": d == today.strftime("%Y-%m-%d")} for d in window]
    return render_template(
        "movie.html", m=m, strip=strip, picked=picked, theatres=theatres,
        embed=youtube_embed(m["trailer_url"]), page=page, has_prev=page > 0, has_next=page < total_pages - 1,
    )


@app.route("/wishlist")
@customer_required
def wishlist_page():
    movies = get_db().execute(
        "SELECT movies.* FROM wishlist JOIN movies ON movies.id=wishlist.movie_id "
        "WHERE wishlist.user_id=? ORDER BY wishlist.created DESC",
        (current_user()["id"],),
    ).fetchall()
    return render_template("wishlist.html", movies=movies)


@app.route("/wishlist/toggle/<int:mid>", methods=["POST"])
@customer_required
def wishlist_toggle(mid):
    db, u = get_db(), current_user()
    if db.execute("SELECT 1 FROM wishlist WHERE user_id=? AND movie_id=?", (u["id"], mid)).fetchone():
        db.execute("DELETE FROM wishlist WHERE user_id=? AND movie_id=?", (u["id"], mid))
        flash("Removed from your wishlist.")
    else:
        if not db.execute("SELECT 1 FROM movies WHERE id=?", (mid,)).fetchone():
            abort(404)
        db.execute("INSERT INTO wishlist (user_id,movie_id,created) VALUES (?,?,?)", (u["id"], mid, fmt(now())))
        flash("Added to your wishlist.")
    db.commit()
    dest = request.form.get("next") or url_for("index")
    return redirect(dest)


# ---------- Auth ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        db = get_db()
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw, pw2 = request.form.get("password", ""), request.form.get("password2", "")
        role = request.form.get("role", "user")
        if role not in ("user", "theater"):
            role = "user"
        err = None
        if not name or not email:
            err = "Fill in every field."
        elif pw != pw2:
            err = "Passwords don't match."
        else:
            err = password_problem(pw)
        if not err and db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            err = "That email is already registered. Log in instead."
        if err:
            flash(err)
        else:
            db.execute(
                "INSERT INTO users (name,email,password_hash,role,created) VALUES (?,?,?,?,?)",
                (name, email, generate_password_hash(pw, method="pbkdf2:sha256:260000"), role, fmt(now())),
            )
            db.commit()
            session.clear()
            session["uid"] = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
            if role == "theater":
                flash("Account created. Now tell us about your theater.")
                return redirect(url_for("theater_setup"))
            flash("Account created. Welcome to Seated.")
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        db = get_db()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        u = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        locked = u and u["locked_until"] and parse(u["locked_until"]) > now()
        if locked:
            mins = int((parse(u["locked_until"]) - now()).total_seconds() // 60) + 1
            flash(f"Too many failed attempts. Try again in {mins} minute(s).")
        elif u and check_password_hash(u["password_hash"], pw):
            db.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?", (u["id"],))
            db.commit()
            session.clear()
            session["uid"] = u["id"]
            return redirect(url_for(role_home(u["role"])))
        else:
            if u:
                attempts = u["failed_attempts"] + 1
                lock = fmt(now() + timedelta(minutes=LOCK_MINUTES)) if attempts >= MAX_ATTEMPTS else None
                db.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?", (attempts, lock, u["id"]))
                db.commit()
                if lock:
                    flash(f"Too many failed attempts. Your account is locked for {LOCK_MINUTES} minutes.")
                else:
                    flash(f"Wrong email or password. {MAX_ATTEMPTS - attempts} attempt(s) left before a lockout.")
            else:
                flash("Wrong email or password.")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ---------- Profile & settings (separate pages) ----------
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    u, db = current_user(), get_db()
    if request.method == "POST":
        form = request.form.get("form")
        if form == "details":
            name, phone = request.form.get("name", "").strip(), request.form.get("phone", "").strip()
            if not name:
                flash("Name can't be empty.")
            else:
                db.execute("UPDATE users SET name=?, phone=? WHERE id=?", (name, phone, u["id"]))
                db.commit()
                flash("Profile updated.")
        elif form == "password":
            cur, new, new2 = request.form.get("current", ""), request.form.get("new", ""), request.form.get("new2", "")
            if not check_password_hash(u["password_hash"], cur):
                flash("Your current password is wrong.")
            elif new != new2:
                flash("New passwords don't match.")
            else:
                err = password_problem(new)
                if err:
                    flash(err)
                else:
                    db.execute(
                        "UPDATE users SET password_hash=? WHERE id=?",
                        (generate_password_hash(new, method="pbkdf2:sha256:260000"), u["id"]),
                    )
                    db.commit()
                    flash("Password changed.")
        return redirect(url_for("profile"))
    bookings_count = db.execute(
        "SELECT COUNT(*) c FROM bookings WHERE user_id=? AND status='Confirmed'", (u["id"],)
    ).fetchone()["c"]
    return render_template("profile.html", u=u, bookings_count=bookings_count)


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    u, db = current_user(), get_db()
    if request.method == "POST":
        form = request.form.get("form")
        if form == "notify":
            db.execute("UPDATE users SET notify_email=? WHERE id=?", (1 if request.form.get("notify_email") else 0, u["id"]))
            db.commit()
            flash("Preferences saved.")
        elif form == "delete":
            if not check_password_hash(u["password_hash"], request.form.get("password", "")):
                flash("Wrong password. Account not deleted.")
                return redirect(url_for("settings"))
            db.execute("DELETE FROM users WHERE id=?", (u["id"],))
            db.commit()
            session.clear()
            flash("Your account and bookings have been deleted.")
            return redirect(url_for("index"))
        return redirect(url_for("settings"))
    return render_template("settings.html", u=u)


# ---------- Booking, payment, cancellation ----------
@app.route("/show/<int:sid>")
@login_required
def show_seats(sid):
    release_expired()
    db = get_db()
    s = db.execute(
        "SELECT shows.*, movies.title, movies.poster_path FROM shows JOIN movies ON movies.id=shows.movie_id WHERE shows.id=?",
        (sid,),
    ).fetchone() or abort(404)
    taken = {r["label"] for r in db.execute("SELECT label FROM booking_seats WHERE show_id=?", (sid,)).fetchall()}
    return render_template("show.html", s=s, taken=taken, rows=ROWS, cols=range(1, COLS + 1))


@app.route("/book/<int:sid>", methods=["POST"])
@customer_required
def book(sid):
    db = get_db()
    s = db.execute("SELECT * FROM shows WHERE id=?", (sid,)).fetchone() or abort(404)
    valid = {f"{r}{c}" for r in ROWS for c in range(1, COLS + 1)}
    labels = sorted({x for x in request.form.get("seats", "").split(",") if x})
    if not labels or len(labels) > 8 or not set(labels) <= valid:
        flash("Pick between 1 and 8 seats.")
        return redirect(url_for("show_seats", sid=sid))
    release_expired()
    subtotal = s["price"] * len(labels)
    fee = compute_fee(subtotal)
    try:
        cur = db.execute(
            "INSERT INTO bookings (user_id,show_id,seat_text,subtotal,fee,amount,status,created) VALUES (?,?,?,?,?,?,?,?)",
            (current_user()["id"], sid, ", ".join(labels), subtotal, fee, subtotal + fee, "Pending", fmt(now())),
        )
        bid = cur.lastrowid
        db.executemany(
            "INSERT INTO booking_seats (show_id,booking_id,label) VALUES (?,?,?)",
            [(sid, bid, l) for l in labels],
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash("One of those seats was just taken. Choose different seats.")
        return redirect(url_for("show_seats", sid=sid))
    return redirect(url_for("pay", bid=bid))


UPI_RE = re.compile(r"^[\w.\-]{2,}@[a-zA-Z]{2,}$")


def card_expiry_valid(exp):
    m = re.match(r"^(0[1-9]|1[0-2])/(\d{2})$", exp.strip())
    if not m:
        return False
    month, year = int(m.group(1)), 2000 + int(m.group(2))
    end_of_month = datetime(year, month, 1) + timedelta(days=32)
    return end_of_month.replace(day=1) > now()


@app.route("/pay/<int:bid>", methods=["GET", "POST"])
@customer_required
def pay(bid):
    db = get_db()
    b = db.execute(
        "SELECT bookings.*, shows.movie_id, shows.theatre, shows.show_time, movies.title FROM bookings "
        "JOIN shows ON shows.id=bookings.show_id JOIN movies ON movies.id=shows.movie_id WHERE bookings.id=?",
        (bid,),
    ).fetchone() or abort(404)
    if b["user_id"] != current_user()["id"] or b["status"] != "Pending":
        abort(404)
    left = int(HOLD_MINUTES * 60 - (now() - parse(b["created"])).total_seconds())
    if left <= 0:
        release_expired()
        flash("Your seat hold expired. Choose your seats again.")
        return redirect(url_for("index"))
    if request.method == "POST":
        method = request.form.get("method", "card")
        err = None
        if method == "card":
            card = request.form.get("card", "").replace(" ", "")
            cvv, exp, name = request.form.get("cvv", ""), request.form.get("exp", ""), request.form.get("name", "").strip()
            if not name:
                err = "Enter the name on the card."
            elif not (card.isdigit() and len(card) == 16):
                err = "Card number must be 16 digits."
            elif not card_expiry_valid(exp):
                err = "Enter a valid, non-expired expiry date (MM/YY)."
            elif not (cvv.isdigit() and len(cvv) == 3):
                err = "CVV must be 3 digits."
        elif method == "upi":
            upi = request.form.get("upi", "").strip()
            if not UPI_RE.match(upi):
                err = "Enter a valid UPI ID, like name@bank."
        else:
            err = "Choose a payment method."
        if err:
            flash(err)
        else:  # Demo gateway. Swap this block for a real Razorpay/Stripe verification + webhook.
            db.execute(
                "UPDATE bookings SET status='Confirmed', payment_method=?, payment_ref=? WHERE id=?",
                (method, "PAY" + secrets.token_hex(4).upper(), bid),
            )
            db.commit()
            return redirect(url_for("confirmation", bid=bid))
    return render_template("pay.html", b=b, left=left)


@app.route("/confirmation/<int:bid>")
@customer_required
def confirmation(bid):
    db = get_db()
    b = db.execute(
        "SELECT bookings.*, shows.theatre, shows.show_time, movies.title, movies.poster_path FROM bookings "
        "JOIN shows ON shows.id=bookings.show_id JOIN movies ON movies.id=shows.movie_id WHERE bookings.id=?",
        (bid,),
    ).fetchone() or abort(404)
    if b["user_id"] != current_user()["id"] or b["status"] != "Confirmed":
        abort(404)
    return render_template("confirmation.html", b=b)


@app.route("/cancel/<int:bid>", methods=["POST"])
@login_required
def cancel(bid):
    db, u = get_db(), current_user()
    b = db.execute(
        "SELECT bookings.*, shows.show_time, shows.theater_id FROM bookings JOIN shows ON shows.id=bookings.show_id WHERE bookings.id=?",
        (bid,),
    ).fetchone() or abort(404)
    owns_theater = u["role"] == "theater" and b["theater_id"] and db.execute(
        "SELECT 1 FROM theaters WHERE id=? AND owner_id=?", (b["theater_id"], u["id"])
    ).fetchone()
    can_manage = u["role"] == "admin" or owns_theater
    if b["user_id"] != u["id"] and not can_manage:
        abort(403)
    hours = (parse(b["show_time"]) - now()).total_seconds() / 3600
    if b["status"] != "Confirmed":
        flash("Only confirmed bookings can be cancelled.")
    elif hours < CANCEL_CUTOFF_HOURS and not can_manage:
        flash(f"Cancellation closes {CANCEL_CUTOFF_HOURS} hours before the show.")
    else:
        pct = 100 if hours >= 24 else 50
        refund = b["amount"] * pct // 100
        db.execute("UPDATE bookings SET status='Cancelled', refund=? WHERE id=?", (refund, bid))
        db.execute("DELETE FROM booking_seats WHERE booking_id=?", (bid,))
        db.commit()
        flash(f"Booking #{bid} cancelled. Refund of ₹{refund} ({pct}%) is on its way.")
    dest = {"admin": "admin_page", "theater": "theater_dashboard"}.get(request.form.get("from"), "dashboard")
    return redirect(url_for(dest))


@app.route("/dashboard")
@customer_required
def dashboard():
    db, u = get_db(), current_user()
    rows = db.execute(
        "SELECT bookings.*, shows.show_time, shows.theatre, movies.title FROM bookings "
        "JOIN shows ON shows.id=bookings.show_id JOIN movies ON movies.id=shows.movie_id "
        "WHERE bookings.user_id=? AND bookings.status!='Pending' ORDER BY shows.show_time DESC",
        (u["id"],),
    ).fetchall()
    bookings = []
    for r in rows:
        b = dict(r)
        show_dt = parse(b["show_time"])
        b["is_upcoming"] = b["status"] == "Confirmed" and show_dt > now()
        b["cancellable"] = b["is_upcoming"] and (show_dt - now()).total_seconds() > CANCEL_CUTOFF_HOURS * 3600
        days = (show_dt.date() - now().date()).days
        b["countdown"] = ("Today" if days == 0 else "Tomorrow" if days == 1 else f"In {days} days") if b["is_upcoming"] else None
        bookings.append(b)
    stats = {
        "Upcoming": sum(1 for b in bookings if b["is_upcoming"]),
        "Total spent": f"₹{sum(b['amount'] for b in bookings if b['status'] == 'Confirmed')}",
        "Wishlist": db.execute("SELECT COUNT(*) c FROM wishlist WHERE user_id=?", (u["id"],)).fetchone()["c"],
    }
    return render_template("dashboard.html", bookings=bookings, stats=stats)


# ---------- Admin ----------
@app.route("/admin")
@admin_required
def admin_page():
    db = get_db()
    today = fmt(now())[:10]
    revenue = db.execute("SELECT COALESCE(SUM(amount),0) r FROM bookings WHERE status='Confirmed'").fetchone()["r"]
    stats = {
        "Revenue": f"₹{revenue}",
        "Confirmed bookings": db.execute("SELECT COUNT(*) c FROM bookings WHERE status='Confirmed'").fetchone()["c"],
        "Theater partners": db.execute("SELECT COUNT(*) c FROM theaters WHERE status='approved'").fetchone()["c"],
        "Movies": db.execute("SELECT COUNT(*) c FROM movies").fetchone()["c"],
    }
    all_movies = db.execute("SELECT * FROM movies ORDER BY title").fetchall()
    now_movies, upcoming_movies = [], []
    for m in all_movies:
        (now_movies if not (m["release_date"] and m["release_date"] > today) else upcoming_movies).append(m)
    shows = db.execute(
        "SELECT shows.*, movies.title FROM shows JOIN movies ON movies.id=shows.movie_id ORDER BY show_time"
    ).fetchall()
    bookings = db.execute(
        "SELECT bookings.*, movies.title, users.name uname FROM bookings "
        "JOIN shows ON shows.id=bookings.show_id JOIN movies ON movies.id=shows.movie_id "
        "JOIN users ON users.id=bookings.user_id WHERE bookings.status!='Pending' ORDER BY bookings.created DESC"
    ).fetchall()
    theaters = db.execute(
        "SELECT theaters.*, users.name owner_name, users.email owner_email FROM theaters "
        "JOIN users ON users.id=theaters.owner_id ORDER BY (theaters.status='pending') DESC, theaters.created DESC"
    ).fetchall()
    customers = db.execute("SELECT * FROM users WHERE role='user' ORDER BY created DESC").fetchall()
    return render_template("admin.html", stats=stats, now_movies=now_movies, upcoming_movies=upcoming_movies,
                           all_movies=all_movies, shows=shows, bookings=bookings, today=today,
                           theaters=theaters, customers=customers)


@app.route("/admin/theater/<int:tid>/<action>", methods=["POST"])
@admin_required
def theater_action(tid, action):
    if action not in ("approve", "reject"):
        abort(404)
    db = get_db()
    db.execute("SELECT 1 FROM theaters WHERE id=?", (tid,)).fetchone() or abort(404)
    db.execute("UPDATE theaters SET status=? WHERE id=?", ("approved" if action == "approve" else "rejected", tid))
    db.commit()
    flash(f"Theater {'approved' if action == 'approve' else 'rejected'}.")
    return redirect(url_for("admin_page"))


@app.route("/admin/user/<int:uid>/delete", methods=["POST"])
@admin_required
def delete_user(uid):
    db = get_db()
    row = db.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
    if not row or row["role"] != "user":
        abort(404)  # this control only removes customer accounts, never admin/theater ones
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    db.commit()
    flash("Customer account removed.")
    return redirect(url_for("admin_page"))


@app.route("/admin/movie", methods=["POST"])
@admin_required
def add_movie():
    f, db = request.form, get_db()
    if not (f.get("title") and f.get("genre") and f.get("duration") and f.get("description")):
        flash("Fill in every movie field.")
        return redirect(url_for("admin_page"))
    poster_path = save_poster(request.files.get("poster_image"))
    if request.files.get("poster_image") and request.files["poster_image"].filename and not poster_path:
        flash("Poster must be a PNG, JPG, WEBP or GIF.")
        return redirect(url_for("admin_page"))
    db.execute(
        "INSERT INTO movies (title,genre,duration,poster_path,trailer_url,release_date,description) VALUES (?,?,?,?,?,?,?)",
        (f["title"], f["genre"], int(f["duration"]), poster_path, f.get("trailer_url") or None,
         f.get("release_date") or None, f["description"]),
    )
    db.commit()
    flash("Movie added.")
    return redirect(url_for("admin_page"))


@app.route("/admin/movie/<int:mid>/edit", methods=["GET", "POST"])
@admin_required
def edit_movie(mid):
    db = get_db()
    m = db.execute("SELECT * FROM movies WHERE id=?", (mid,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form
        if not (f.get("title") and f.get("genre") and f.get("duration") and f.get("description")):
            flash("Fill in every movie field.")
            return redirect(url_for("edit_movie", mid=mid))
        poster_path = m["poster_path"]
        new_file = request.files.get("poster_image")
        if new_file and new_file.filename:
            saved = save_poster(new_file)
            if not saved:
                flash("Poster must be a PNG, JPG, WEBP or GIF.")
                return redirect(url_for("edit_movie", mid=mid))
            if poster_path:
                old_path = os.path.join(app.static_folder, poster_path)
                if os.path.exists(old_path):
                    os.remove(old_path)
            poster_path = saved
        elif request.form.get("remove_poster"):
            if poster_path:
                old_path = os.path.join(app.static_folder, poster_path)
                if os.path.exists(old_path):
                    os.remove(old_path)
            poster_path = None
        db.execute(
            "UPDATE movies SET title=?, genre=?, duration=?, poster_path=?, trailer_url=?, release_date=?, description=? WHERE id=?",
            (f["title"], f["genre"], int(f["duration"]), poster_path, f.get("trailer_url") or None,
             f.get("release_date") or None, f["description"], mid),
        )
        db.commit()
        flash(f"\u201c{f['title']}\u201d updated.")
        return redirect(url_for("admin_page"))
    return render_template("edit_movie.html", m=m)


@app.route("/admin/show", methods=["POST"])
@admin_required
def add_show():
    f, db = request.form, get_db()
    try:
        dt = datetime.fromisoformat(f["show_time"])
    except ValueError:
        flash("Pick a valid date and time.")
        return redirect(url_for("admin_page"))
    db.execute(
        "INSERT INTO shows (movie_id,theatre,show_time,price) VALUES (?,?,?,?)",
        (int(f["movie_id"]), f["theatre"], fmt(dt), int(f["price"])),
    )
    db.commit()
    flash("Show added.")
    return redirect(url_for("admin_page"))


@app.route("/admin/delete/<kind>/<int:oid>", methods=["POST"])
@admin_required
def delete(kind, oid):
    table = {"movie": "movies", "show": "shows"}.get(kind) or abort(404)
    db = get_db()
    if kind == "movie":
        row = db.execute("SELECT poster_path FROM movies WHERE id=?", (oid,)).fetchone()
        if row and row["poster_path"]:
            path = os.path.join(app.static_folder, row["poster_path"])
            if os.path.exists(path):
                os.remove(path)
    db.execute(f"DELETE FROM {table} WHERE id=?", (oid,))
    db.commit()
    flash(f"{kind.title()} deleted.")
    return redirect(url_for("admin_page"))


# ---------- Theater partners ----------
@app.route("/theater/setup", methods=["GET", "POST"])
@theater_required
def theater_setup():
    db, u = get_db(), current_user()
    existing = db.execute("SELECT * FROM theaters WHERE owner_id=?", (u["id"],)).fetchone()
    if existing:
        return redirect(url_for("theater_dashboard"))
    if request.method == "POST":
        f = request.form
        if not (f.get("name") and f.get("city")):
            flash("Fill in your theater's name and city.")
        else:
            try:
                screens = max(1, int(f.get("screens") or 1))
            except ValueError:
                screens = 1
            db.execute(
                "INSERT INTO theaters (owner_id,name,city,address,screens,status,created) VALUES (?,?,?,?,?,?,?)",
                (u["id"], f["name"].strip(), f["city"].strip(), f.get("address", "").strip() or None, screens,
                 "pending", fmt(now())),
            )
            db.commit()
            flash("Theater submitted. An admin will review it before you can add showtimes.")
            return redirect(url_for("theater_dashboard"))
    return render_template("theater_setup.html")


@app.route("/theater/dashboard")
@theater_required
def theater_dashboard():
    db, u = get_db(), current_user()
    theater = db.execute("SELECT * FROM theaters WHERE owner_id=?", (u["id"],)).fetchone()
    if not theater:
        return redirect(url_for("theater_setup"))
    shows, movies, bookings = [], [], []
    stats = {"Revenue": "₹0", "Confirmed bookings": 0, "Showtimes": 0}
    if theater["status"] == "approved":
        shows = db.execute(
            "SELECT shows.*, movies.title FROM shows JOIN movies ON movies.id=shows.movie_id "
            "WHERE shows.theater_id=? ORDER BY show_time", (theater["id"],)
        ).fetchall()
        revenue = db.execute(
            "SELECT COALESCE(SUM(bookings.amount),0) r FROM bookings JOIN shows ON shows.id=bookings.show_id "
            "WHERE shows.theater_id=? AND bookings.status='Confirmed'", (theater["id"],)
        ).fetchone()["r"]
        confirmed = db.execute(
            "SELECT COUNT(*) c FROM bookings JOIN shows ON shows.id=bookings.show_id "
            "WHERE shows.theater_id=? AND bookings.status='Confirmed'", (theater["id"],)
        ).fetchone()["c"]
        stats = {"Revenue": f"₹{revenue}", "Confirmed bookings": confirmed, "Showtimes": len(shows)}
        movies = db.execute("SELECT * FROM movies ORDER BY title").fetchall()
        bookings = db.execute(
            "SELECT bookings.*, movies.title, users.name uname FROM bookings "
            "JOIN shows ON shows.id=bookings.show_id JOIN movies ON movies.id=shows.movie_id "
            "JOIN users ON users.id=bookings.user_id "
            "WHERE shows.theater_id=? AND bookings.status!='Pending' ORDER BY bookings.created DESC LIMIT 30",
            (theater["id"],),
        ).fetchall()
    return render_template("theater_dashboard.html", theater=theater, shows=shows, stats=stats, movies=movies, bookings=bookings)


@app.route("/theater/show", methods=["POST"])
@theater_required
def theater_add_show():
    db, u = get_db(), current_user()
    theater = db.execute("SELECT * FROM theaters WHERE owner_id=?", (u["id"],)).fetchone()
    if not theater or theater["status"] != "approved":
        abort(403)
    f = request.form
    try:
        dt = datetime.fromisoformat(f.get("show_time", ""))
        movie_id, price = int(f["movie_id"]), int(f["price"])
    except (ValueError, KeyError):
        flash("Fill in every field with a valid date, time and price.")
        return redirect(url_for("theater_dashboard"))
    db.execute(
        "INSERT INTO shows (movie_id,theater_id,theatre,show_time,price) VALUES (?,?,?,?,?)",
        (movie_id, theater["id"], theater["name"], fmt(dt), price),
    )
    db.commit()
    flash("Showtime added.")
    return redirect(url_for("theater_dashboard"))


@app.route("/theater/show/<int:sid>/delete", methods=["POST"])
@theater_required
def theater_delete_show(sid):
    db, u = get_db(), current_user()
    theater = db.execute("SELECT * FROM theaters WHERE owner_id=?", (u["id"],)).fetchone()
    show = db.execute("SELECT * FROM shows WHERE id=?", (sid,)).fetchone()
    if not theater or not show or show["theater_id"] != theater["id"]:
        abort(403)
    db.execute("DELETE FROM shows WHERE id=?", (sid,))
    db.commit()
    flash("Showtime removed.")
    return redirect(url_for("theater_dashboard"))


# ---------- Seed data ----------
def seed():
    db = get_db()
    if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return
    db.execute(
        "INSERT INTO users (name,email,password_hash,role,created) VALUES (?,?,?,'admin',?)",
        ("Admin", "admin@seated.com",
         generate_password_hash(os.environ.get("ADMIN_PASSWORD", "Admin@1234"), method="pbkdf2:sha256:260000"),
         fmt(now())),
    )
    data = [
        ("Midnight Monsoon", "Thriller", 132, "A night-shift cab driver picks up the wrong passenger in a flooded Chennai.", None),
        ("The Last Filter Coffee", "Comedy", 118, "Three retired friends try to save their neighbourhood cafe from a chain takeover.", None),
        ("Orbit Nine", "Sci-Fi", 141, "A repair crew on a failing space station has nine hours to reach home.", None),
    ]
    base = now().replace(minute=0, second=0, microsecond=0)
    theatres = ["Sathyam Screen 1", "PVR Ambattur", "AGS Cinemas"]
    for i, (t, g_, d, desc, poster) in enumerate(data):
        cur = db.execute(
            "INSERT INTO movies (title,genre,duration,poster_path,trailer_url,release_date,description) VALUES (?,?,?,?,?,?,?)",
            (t, g_, d, poster, None, None, desc),
        )
        mid = cur.lastrowid
        for day in (1, 2, 3):
            db.execute(
                "INSERT INTO shows (movie_id,theatre,show_time,price) VALUES (?,?,?,?)",
                (mid, theatres[i], fmt(base + timedelta(days=day, hours=i * 2 + 1)), 180 + i * 30),
            )
    # one upcoming release with no shows yet, to demonstrate the "Coming soon" row
    db.execute(
        "INSERT INTO movies (title,genre,duration,poster_path,trailer_url,release_date,description) VALUES (?,?,?,?,?,?,?)",
        ("Paper Kites", "Drama", 108, None, None, (now() + timedelta(days=14)).strftime("%Y-%m-%d"),
         "A letter arrives twenty years late and a family has to decide what to do with it."),
    )
    db.commit()


with app.app_context():
    seed()

if __name__ == "__main__":
    # host="0.0.0.0" makes the app reachable from other devices (like your phone)
    # on the same Wi-Fi network, via your computer's local IP instead of 127.0.0.1.
    app.run(debug=True, host="0.0.0.0")
