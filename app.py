
import os
from datetime import datetime, timezone
from functools import wraps
from dotenv import load_dotenv
load_dotenv()
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for
)

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash


# =====================================================
# INITIALIZATION
# =====================================================

db = SQLAlchemy()


def current_utc_time():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_datetime(value):
    """Parse an ISO datetime into a naive UTC datetime."""

    if not value:
        raise ValueError("Expiry date is required.")

    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(
            timezone.utc
        ).replace(tzinfo=None)

    # Timezone-free datetime-local values retain
    # the existing application's UTC interpretation.
    return parsed


# =====================================================
# DATABASE MODELS
# =====================================================

class User(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    email = db.Column(
        db.String(120),
        unique=True,
        nullable=False
    )

    password = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(20),
        nullable=False
    )


class Donation(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    # Donor information
    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    donor_name = db.Column(
        db.String(100),
        nullable=False
    )

    # Food information
    food_name = db.Column(
        db.String(100),
        nullable=False
    )

    quantity = db.Column(
        db.String(100),
        nullable=False
    )

    location = db.Column(
        db.String(200),
        nullable=False
    )

    expires_at = db.Column(
        db.DateTime,
        nullable=False
    )

    notes = db.Column(db.Text)

    # NGO information
    claimed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    claimed_by = db.Column(
        db.String(100)
    )

    status = db.Column(
        db.String(20),
        default="Available",
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=current_utc_time
    )


# =====================================================
# API SERIALIZATION
# =====================================================

def donation_to_dict(donation):

    return {
        "id": donation.id,
        "donor_id": donation.donor_id,
        "donor_name": donation.donor_name,
        "food_name": donation.food_name,
        "quantity": donation.quantity,
        "location": donation.location,
        "expires_at": (
            donation.expires_at.isoformat()
            if donation.expires_at else None
        ),
        "notes": donation.notes,
        "claimed_by_id": donation.claimed_by_id,
        "claimed_by": donation.claimed_by,
        "status": donation.status,
        "created_at": (
            donation.created_at.isoformat()
            if donation.created_at else None
        )
    }


# =====================================================
# APPLICATION FACTORY
# =====================================================

def create_app(test_config=None):

    app = Flask(
        __name__,
        instance_relative_config=True
    )

    # PostgreSQL for deployment
    # SQLite for local development

    database_url = os.environ.get("DATABASE_URL")

    if database_url:

        if database_url.startswith("postgres://"):

            database_url = database_url.replace(
                "postgres://",
                "postgresql+psycopg://",
                1
            )

        elif database_url.startswith("postgresql://"):

            database_url = database_url.replace(
                "postgresql://",
                "postgresql+psycopg://",
                1
            )

    else:

        database_url = "sqlite:///foodbridge.db"

    app.config.from_mapping(

        SECRET_KEY=os.environ.get(
            "SECRET_KEY",
            "change-this-secret-before-deployment"
        ),

        SQLALCHEMY_DATABASE_URI=database_url,

        SQLALCHEMY_TRACK_MODIFICATIONS=False

    )

    if test_config:
        app.config.update(test_config)

    os.makedirs(
        app.instance_path,
        exist_ok=True
    )

    db.init_app(app)

    with app.app_context():
        db.create_all()

    # =================================================
    # AUTHENTICATION DECORATORS
    # =================================================

    def login_required(function):

        @wraps(function)
        def wrapper(*args, **kwargs):

            if "user_id" not in session:

                if request.path.startswith("/api/"):

                    return jsonify({
                        "error": "Authentication required."
                    }), 401

                flash(
                    "Please log in first.",
                    "warning"
                )

                return redirect(url_for("login"))

            user = db.session.get(
                User,
                session["user_id"]
            )

            if user is None:

                session.clear()

                if request.path.startswith("/api/"):

                    return jsonify({
                        "error": "Please log in again."
                    }), 401

                flash(
                    "Please log in again.",
                    "warning"
                )

                return redirect(url_for("login"))

            return function(*args, **kwargs)

        return wrapper

    def role_required(required_role):

        def decorator(function):

            @wraps(function)
            @login_required
            def wrapper(*args, **kwargs):

                user = db.session.get(
                    User,
                    session["user_id"]
                )

                if user.role != required_role:

                    if request.path.startswith("/api/"):

                        return jsonify({
                            "error": "You do not have permission."
                        }), 403

                    flash(
                        "You do not have permission to perform this action.",
                        "danger"
                    )

                    return redirect(url_for("home"))

                return function(*args, **kwargs)

            return wrapper

        return decorator

    # =================================================
    # AUTOMATIC FOOD EXPIRY
    # =================================================

    @app.before_request
    def expire_old_donations():

        expired_donations = Donation.query.filter(

            Donation.status.in_([
                "Available",
                "Claimed"
            ]),

            Donation.expires_at <= current_utc_time()

        ).all()

        if expired_donations:

            for donation in expired_donations:

                donation.status = "Expired"

            db.session.commit()

    # =================================================
    # HOME PAGE
    # =================================================

    @app.route("/")
    def home():

        query = Donation.query

        search_text = request.args.get(
            "q", ""
        ).strip()

        location = request.args.get(
            "location", ""
        ).strip()

        status = request.args.get(
            "status", ""
        ).strip()

        if search_text:

            query = query.filter(
                Donation.food_name.ilike(
                    f"%{search_text}%"
                )
            )

        if location:

            query = query.filter(
                Donation.location.ilike(
                    f"%{location}%"
                )
            )

        if status in [
            "Available",
            "Claimed",
            "Completed",
            "Expired"
        ]:

            query = query.filter_by(
                status=status
            )

        donations = query.order_by(
            Donation.created_at.desc()
        ).all()

        stats = {

            "total": Donation.query.count(),

            "available": Donation.query.filter_by(
                status="Available"
            ).count(),

            "claimed": Donation.query.filter_by(
                status="Claimed"
            ).count(),

            "completed": Donation.query.filter_by(
                status="Completed"
            ).count()

        }

        user = None

        if "user_id" in session:

            user = db.session.get(
                User,
                session["user_id"]
            )

        return render_template(

            "index.html",

            donations=donations,

            stats=stats,

            now=current_utc_time(),

            user=user

        )

    # =================================================
    # DONOR DASHBOARD
    # =================================================

    @app.route("/donor-dashboard")
    @role_required("donor")
    def donor_dashboard():

        user = db.session.get(
            User,
            session["user_id"]
        )

        donations = Donation.query.filter_by(

            donor_id=user.id

        ).order_by(

            Donation.created_at.desc()

        ).all()

        return render_template(

            "donor_dashboard.html",

            user=user,

            donations=donations,

            total_donations=len(donations),

            available_donations=sum(
                d.status == "Available"
                for d in donations
            ),

            completed_donations=sum(
                d.status == "Completed"
                for d in donations
            )

        )

    # =================================================
    # NGO DASHBOARD
    # =================================================

    @app.route("/ngo-dashboard")
    @role_required("ngo")
    def ngo_dashboard():

        user = db.session.get(
            User,
            session["user_id"]
        )

        available_food = Donation.query.filter_by(

            status="Available"

        ).order_by(

            Donation.created_at.desc()

        ).all()

        my_claimed_food = Donation.query.filter_by(

            claimed_by_id=user.id,

            status="Claimed"

        ).order_by(

            Donation.created_at.desc()

        ).all()

        completed_donations = Donation.query.filter_by(

            claimed_by_id=user.id,

            status="Completed"

        ).count()

        return render_template(

            "ngo_dashboard.html",

            user=user,

            available_food=available_food,

            my_claimed_food=my_claimed_food,

            available_donations=len(available_food),

            claimed_donations=len(my_claimed_food),

            completed_donations=completed_donations

        )

    # =================================================
    # REGISTRATION
    # =================================================

    @app.route("/register", methods=["GET", "POST"])
    def register():

        if request.method == "POST":

            name = request.form.get(
                "name", ""
            ).strip()

            email = request.form.get(
                "email", ""
            ).strip().lower()

            password = request.form.get(
                "password", ""
            )

            role = request.form.get(
                "role", ""
            )

            if not name or not email or not password:

                flash(
                    "Please complete all required fields.",
                    "danger"
                )

                return redirect(url_for("register"))

            if len(password) < 8:

                flash(
                    "Password must contain at least 8 characters.",
                    "danger"
                )

                return redirect(url_for("register"))

            if role not in ["donor", "ngo"]:

                flash(
                    "Please select a valid account type.",
                    "danger"
                )

                return redirect(url_for("register"))

            existing_user = User.query.filter_by(
                email=email
            ).first()

            if existing_user:

                flash(
                    "An account with this email already exists.",
                    "danger"
                )

                return redirect(url_for("register"))

            new_user = User(

                name=name,

                email=email,

                password=generate_password_hash(
                    password
                ),

                role=role

            )

            db.session.add(new_user)

            db.session.commit()

            flash(
                "Registration successful! Please log in.",
                "success"
            )

            return redirect(url_for("login"))

        return render_template("register.html")

    # =================================================
    # LOGIN
    # =================================================

    @app.route("/login", methods=["GET", "POST"])
    def login():

        if request.method == "POST":

            email = request.form.get(
                "email", ""
            ).strip().lower()

            password = request.form.get(
                "password", ""
            )

            user = User.query.filter_by(
                email=email
            ).first()

            if user and check_password_hash(
                user.password,
                password
            ):

                session.clear()

                session["user_id"] = user.id

                flash(
                    f"Welcome back, {user.name}!",
                    "success"
                )

                if user.role == "donor":

                    return redirect(
                        url_for("donor_dashboard")
                    )

                return redirect(
                    url_for("ngo_dashboard")
                )

            flash(
                "Invalid email or password.",
                "danger"
            )

        return render_template("login.html")

    # =================================================
    # LOGOUT
    # =================================================

    @app.route("/logout")
    @login_required
    def logout():

        session.clear()

        flash(
            "You have been logged out.",
            "success"
        )

        return redirect(url_for("home"))

    # =================================================
    # ADD DONATION
    # =================================================

    @app.route("/donate", methods=["POST"])
    @role_required("donor")
    def donate():

        user = db.session.get(
            User,
            session["user_id"]
        )

        food_name = request.form.get(
            "food_name", ""
        ).strip()

        quantity = request.form.get(
            "quantity", ""
        ).strip()

        location = request.form.get(
            "location", ""
        ).strip()

        expiry = request.form.get(
            "expires_at", ""
        ).strip()

        notes = request.form.get(
            "notes", ""
        ).strip()

        if not all([
            food_name,
            quantity,
            location,
            expiry
        ]):

            flash(
                "Please fill in all required fields.",
                "danger"
            )

            return redirect(url_for("home"))

        try:

            expiry_date = parse_datetime(expiry)

        except (ValueError, TypeError):

            flash(
                "Invalid expiry date.",
                "danger"
            )

            return redirect(url_for("home"))

        if expiry_date <= current_utc_time():

            flash(
                "Expiry date must be in the future.",
                "danger"
            )

            return redirect(url_for("home"))

        donation = Donation(

            donor_id=user.id,

            donor_name=user.name,

            food_name=food_name,

            quantity=quantity,

            location=location,

            expires_at=expiry_date,

            notes=notes

        )

        db.session.add(donation)

        db.session.commit()

        flash(
            "Food donation added successfully!",
            "success"
        )

        return redirect(url_for("home"))

    # =================================================
    # NGO CLAIMS FOOD
    # =================================================

    @app.route(
        "/claim/<int:donation_id>",
        methods=["POST"]
    )
    @role_required("ngo")
    def claim(donation_id):

        donation = db.get_or_404(
            Donation,
            donation_id
        )

        user = db.session.get(
            User,
            session["user_id"]
        )

        if donation.status != "Available":

            flash(
                "This donation is no longer available.",
                "warning"
            )

        elif donation.expires_at <= current_utc_time():

            donation.status = "Expired"

            db.session.commit()

            flash(
                "This donation has expired.",
                "warning"
            )

        else:

            donation.claimed_by_id = user.id

            donation.claimed_by = user.name

            donation.status = "Claimed"

            db.session.commit()

            flash(
                "Food successfully claimed!",
                "success"
            )

        return redirect(url_for("home"))

    # =================================================
    # COMPLETE DONATION
    # =================================================

    @app.route(
        "/complete/<int:donation_id>",
        methods=["POST"]
    )
    @role_required("ngo")
    def complete(donation_id):

        donation = db.get_or_404(
            Donation,
            donation_id
        )

        user = db.session.get(
            User,
            session["user_id"]
        )

        if donation.status != "Claimed":

            flash(
                "This donation is not currently claimed.",
                "warning"
            )

        elif donation.claimed_by_id != user.id:

            flash(
                "Only the claiming NGO can complete this donation.",
                "danger"
            )

        else:

            donation.status = "Completed"

            db.session.commit()

            flash(
                "Donation marked as completed!",
                "success"
            )

        return redirect(url_for("home"))

    # =================================================
    # REST API - LIST AND CREATE DONATIONS
    # =================================================

    @app.route(
        "/api/donations",
        methods=["GET", "POST"]
    )
    def api_donations():

        if request.method == "GET":

            query = Donation.query

            q = request.args.get(
                "q", ""
            ).strip()

            location = request.args.get(
                "location", ""
            ).strip()

            status = request.args.get(
                "status", ""
            ).strip()

            if q:

                query = query.filter(
                    Donation.food_name.ilike(
                        f"%{q}%"
                    )
                )

            if location:

                query = query.filter(
                    Donation.location.ilike(
                        f"%{location}%"
                    )
                )

            if status in [
                "Available",
                "Claimed",
                "Completed",
                "Expired"
            ]:

                query = query.filter_by(
                    status=status
                )

            items = query.order_by(
                Donation.created_at.desc()
            ).all()

            return jsonify([
                donation_to_dict(item)
                for item in items
            ])

        if "user_id" not in session:

            return jsonify({
                "error": "Login as a donor to create a donation."
            }), 401

        user = db.session.get(
            User,
            session["user_id"]
        )

        if not user or user.role != "donor":

            return jsonify({
                "error": "Only donors can create donations."
            }), 403

        data = request.get_json(silent=True) or {}

        required = [
            "food_name",
            "quantity",
            "location",
            "expires_at"
        ]

        if any(
            not str(data.get(key, "")).strip()
            for key in required
        ):

            return jsonify({
                "error": (
                    "food_name, quantity, location "
                    "and expires_at are required."
                )
            }), 400

        try:

            expiry_date = parse_datetime(
                data["expires_at"]
            )

        except (ValueError, TypeError):

            return jsonify({
                "error": "expires_at must be a valid ISO datetime."
            }), 400

        if expiry_date <= current_utc_time():

            return jsonify({
                "error": "Expiry date must be in the future."
            }), 400

        donation = Donation(

            donor_id=user.id,

            donor_name=user.name,

            food_name=str(
                data["food_name"]
            ).strip(),

            quantity=str(
                data["quantity"]
            ).strip(),

            location=str(
                data["location"]
            ).strip(),

            expires_at=expiry_date,

            notes=str(
                data.get("notes", "")
            ).strip()

        )

        db.session.add(donation)

        db.session.commit()

        return jsonify(
            donation_to_dict(donation)
        ), 201

    # =================================================
    # REST API - DONATION DETAILS
    # =================================================

    @app.route(
        "/api/donations/<int:donation_id>"
    )
    def api_donation_detail(donation_id):

        donation = db.get_or_404(
            Donation,
            donation_id
        )

        return jsonify(
            donation_to_dict(donation)
        )

    # =================================================
    # REST API - CLAIM DONATION
    # =================================================

    @app.route(
        "/api/donations/<int:donation_id>/claim",
        methods=["POST"]
    )
    @role_required("ngo")
    def api_claim(donation_id):

        donation = db.get_or_404(
            Donation,
            donation_id
        )

        user = db.session.get(
            User,
            session["user_id"]
        )

        if donation.status != "Available":

            return jsonify({
                "error": "Donation is not available."
            }), 409

        if donation.expires_at <= current_utc_time():

            donation.status = "Expired"

            db.session.commit()

            return jsonify({
                "error": "Donation has expired."
            }), 409

        donation.claimed_by_id = user.id

        donation.claimed_by = user.name

        donation.status = "Claimed"

        db.session.commit()

        return jsonify(
            donation_to_dict(donation)
        )

    # =================================================
    # REST API - COMPLETE DONATION
    # =================================================

    @app.route(
        "/api/donations/<int:donation_id>/complete",
        methods=["POST"]
    )
    @role_required("ngo")
    def api_complete(donation_id):

        donation = db.get_or_404(
            Donation,
            donation_id
        )

        user = db.session.get(
            User,
            session["user_id"]
        )

        if donation.status != "Claimed":

            return jsonify({
                "error": "Donation is not currently claimed."
            }), 409

        if donation.claimed_by_id != user.id:

            return jsonify({
                "error": (
                    "Only the claiming NGO can complete "
                    "this donation."
                )
            }), 403

        donation.status = "Completed"

        db.session.commit()

        return jsonify(
            donation_to_dict(donation)
        )

    # =================================================
    # REST API - USER DONATION HISTORY
    # =================================================

    @app.route("/api/history")
    @login_required
    def api_history():

        user = db.session.get(
            User,
            session["user_id"]
        )

        if user.role == "donor":

            history = Donation.query.filter_by(
                donor_id=user.id
            )

        else:

            history = Donation.query.filter_by(
                claimed_by_id=user.id
            )

        items = history.order_by(
            Donation.created_at.desc()
        ).all()

        return jsonify([
            donation_to_dict(item)
            for item in items
        ])

    return app


# =====================================================
# APPLICATION ENTRY POINT
# =====================================================

app = create_app()


if __name__ == "__main__":

    app.run(debug=True)
