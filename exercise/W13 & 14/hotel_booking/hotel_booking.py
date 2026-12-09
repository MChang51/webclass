import os
import re
from contextlib import closing
from datetime import date
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import FlaskForm
from psycopg2.extras import RealDictCursor
from sqlalchemy.exc import SQLAlchemyError
from wtforms import DateField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, ValidationError

load_dotenv(Path(__file__).with_name(".env"), interpolate=False)

app = Flask(__name__, template_folder=".", static_folder="static")


def connect_database():
    return psycopg2.connect(connect_timeout=5)


app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY"),
    SQLALCHEMY_DATABASE_URI="postgresql+psycopg2://",
    SQLALCHEMY_ENGINE_OPTIONS={"creator": connect_database},
)
db = SQLAlchemy(app)

ADMIN_FILTERS = ("booking_id", "guest_name", "start_date", "end_date")


def query_bookings(sql, parameters):
    connection = connect_database()
    with closing(connection), connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(sql, parameters)
        return cursor.fetchall()


def parse_booking_id(value):
    prefix = "B-" if value.upper().startswith("B-") else ""
    value = value[len(prefix):]
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Enter a numeric booking ID or a booking code such as B-1.")
    digits = value.lstrip("0")
    if not digits or len(digits) > 19 or int(digits) > 2**63 - 1:
        raise ValueError("Enter a booking ID from 1 to 9223372036854775807.")
    return prefix + digits


class Room(db.Model):
    room_number = db.Column(db.String(10), primary_key=True)
    room_type = db.Column(db.String(50), nullable=False)
    price_per_night = db.Column(db.Numeric(10, 2), nullable=False)
    max_guests = db.Column(db.Integer, nullable=False)


class Guest(db.Model):
    guest_id = db.Column(db.Integer, db.Identity(), primary_key=True)
    guest_name = db.Column(db.String(255), nullable=False)
    contact_info = db.Column(db.String(255), nullable=False)


class Booking(db.Model):
    booking_id = db.Column(db.Integer, db.Identity(), primary_key=True)
    guest_id = db.Column(db.Integer, db.ForeignKey("guest.guest_id"), nullable=False)
    room_number = db.Column(db.String(10), db.ForeignKey("room.room_number"), nullable=False)
    check_in_date = db.Column(db.Date, nullable=False)
    check_out_date = db.Column(db.Date, nullable=False)
    total_price = db.Column(db.Numeric(14, 2), nullable=False)
    booking_date = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    guest = db.relationship(Guest)


class BookingForm(FlaskForm):
    guest_name = StringField("Guest name", validators=[DataRequired(), Length(max=255)])
    room_number = SelectField("Room number", validators=[DataRequired()])
    check_in_date = DateField("Check-in date", validators=[DataRequired()])
    check_out_date = DateField("Check-out date", validators=[DataRequired()])
    contact_info = StringField("Contact information", validators=[DataRequired(), Length(max=255)])
    submit = SubmitField("Book now")

    def validate_check_out_date(self, field):
        if self.check_in_date.data and field.data <= self.check_in_date.data:
            raise ValidationError("Check-out must be after check-in.")


@app.route("/booking", methods=["GET", "POST"])
def create_booking():
    if not app.secret_key:
        return render_template(
            "booking.html", error="Booking is unavailable until the application secret is configured."
        ), 503

    form = BookingForm()
    try:
        rooms = {
            room.room_number: room for room in db.session.scalars(db.select(Room).order_by(Room.room_number))
        }
        if not rooms:
            return render_template("booking.html", error="There are no rooms available to book."), 503
        form.room_number.choices = [
            (room.room_number, f"{room.room_number} · {room.room_type} · NT${room.price_per_night:,.2f} per night")
            for room in rooms.values()
        ]
        if not form.validate_on_submit():
            return render_template("booking.html", form=form), 400 if form.is_submitted() else 200

        room = rooms[form.room_number.data]
        check_in = form.check_in_date.data
        check_out = form.check_out_date.data
        # Serialize reservations for the same room until this transaction ends.
        db.session.execute(
            db.text("SELECT pg_advisory_xact_lock(hashtext('hotel_booking.room'), hashtext(:room))"),
            {"room": room.room_number},
        )
        conflict = db.session.scalar(db.text("""
            SELECT 1 FROM public.booking_lookup
            WHERE :room = ANY(room_numbers) AND check_in_date < :check_out AND check_out_date > :check_in
            LIMIT 1
            """), {"room": room.room_number, "check_in": check_in, "check_out": check_out})
        if conflict is not None:
            form.room_number.errors = ["This room is already booked for part of the selected stay."]
            return render_template("booking.html", form=form), 409

        reservation = Booking(
            guest=Guest(guest_name=form.guest_name.data.strip(), contact_info=form.contact_info.data.strip()),
            room_number=room.room_number,
            check_in_date=check_in,
            check_out_date=check_out,
            total_price=room.price_per_night * (check_out - check_in).days,
        )
        db.session.add(reservation)
        db.session.flush()
        book_id = f"B-{reservation.booking_id}"
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.error("Could not process the room booking")
        return render_template("booking.html", error="Booking is temporarily unavailable."), 503

    flash(f"Booking confirmed. Your booking ID is {book_id}.")
    return redirect(url_for("index", booking_id=book_id), code=303)


@app.get("/")
def index():
    booking_id = request.args.get("booking_id")
    if booking_id is None:
        return render_template("hotel_booking.html")

    booking_id = booking_id.strip()
    try:
        book_id = parse_booking_id(booking_id)
    except ValueError as error:
        return render_template("hotel_booking.html", booking_id=booking_id, error=str(error)), 400

    try:
        bookings = query_bookings(
            """
            SELECT book_id, check_in_date, check_out_date, room_numbers, total_price
            FROM public.booking_lookup
            WHERE book_id = %s
            """,
            (book_id,),
        )
    except psycopg2.Error:
        app.logger.exception("Booking status query failed")
        return render_template(
            "hotel_booking.html", booking_id=booking_id, error="Booking lookup is temporarily unavailable."
        ), 503

    booking = bookings[0] if bookings else None
    return render_template("hotel_booking.html", booking_id=booking_id, booking=booking)


def admin_conditions(filters):
    conditions = []
    parameters = []
    if filters["booking_id"]:
        conditions.append("book_id = %s")
        parameters.append(parse_booking_id(filters["booking_id"]))
    if filters["guest_name"]:
        conditions.append("strpos(lower(booker_name), lower(%s)) > 0")
        parameters.append(filters["guest_name"])

    try:
        start_date = date.fromisoformat(filters["start_date"]) if filters["start_date"] else None
        end_date = date.fromisoformat(filters["end_date"]) if filters["end_date"] else None
    except ValueError:
        raise ValueError("Enter valid dates.") from None
    if start_date and end_date and start_date > end_date:
        raise ValueError("End date must be on or after the start date.")

    if start_date:
        conditions.append("check_out_date > %s")
        parameters.append(start_date)
    if end_date:
        conditions.append("check_in_date <= %s")
        parameters.append(end_date)

    return conditions, parameters


@app.get("/admin")
def admin():
    filters = {field: request.args.get(field, "").strip() for field in ADMIN_FILTERS}
    if not any(field in request.args for field in ADMIN_FILTERS):
        return render_template("hotel_booking_admin.html", filters=filters)

    try:
        conditions, parameters = admin_conditions(filters)
    except ValueError as error:
        return render_template("hotel_booking_admin.html", filters=filters, error=str(error)), 400

    where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
    try:
        bookings = query_bookings(
            f"""
            SELECT book_id, booker_name, contacts, check_in_date, check_out_date, room_numbers
            FROM public.booking_lookup
            {where_clause}
            ORDER BY check_in_date DESC, sequence_id DESC, book_id DESC
            """,
            parameters,
        )
    except psycopg2.Error:
        app.logger.exception("Admin booking query failed")
        return render_template(
            "hotel_booking_admin.html", filters=filters, error="Booking search is temporarily unavailable."
        ), 503

    return render_template("hotel_booking_admin.html", filters=filters, bookings=bookings)


if __name__ == "__main__":
    app.run(port=5001, load_dotenv=False)
