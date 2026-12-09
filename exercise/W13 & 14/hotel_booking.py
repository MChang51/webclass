import os
import re
from contextlib import closing
from datetime import date

import psycopg2
from flask import Flask, render_template, request
from psycopg2.extras import RealDictCursor

app = Flask(__name__, template_folder=".", static_folder="static")

# Older orders can store their room assignments in BookRoom instead.
ROOM_NUMBERS = """
    CASE WHEN cardinality(booked_rooms) > 0 THEN booked_rooms
         ELSE ARRAY(
             SELECT DISTINCT room_id
             FROM "BookRoom"
             WHERE "BookRoom".book_id = "BookOrder".book_id
             ORDER BY room_id
         )
    END AS room_numbers
"""

ADMIN_FILTERS = ("booking_id", "guest_name", "start_date", "end_date")


def query_bookings(sql, parameters):
    connection = psycopg2.connect(
        dbname=os.environ.get("PGDATABASE", "hotel"),
        user=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD"),
        host=os.environ.get("PGHOST", "localhost"),
        port=os.environ.get("PGPORT", "5432"),
        connect_timeout=5,
    )
    with closing(connection), connection.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(sql, parameters)
        return cursor.fetchall()


def parse_booking_id(value):
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Enter a booking ID using digits only.")
    digits = value.lstrip("0")
    if not digits or len(digits) > 19 or int(digits) > 2**63 - 1:
        raise ValueError("Enter a booking ID from 1 to 9223372036854775807.")
    return int(digits)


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
            f"""
            SELECT book_id, check_in_date, check_out_date, {ROOM_NUMBERS}
            FROM "BookOrder"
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
            SELECT book_id, booker_name, booker_phone, booker_email,
                   check_in_date, check_out_date, {ROOM_NUMBERS}
            FROM "BookOrder"
            {where_clause}
            ORDER BY check_in_date DESC, book_id DESC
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
    app.run(port=5001)
