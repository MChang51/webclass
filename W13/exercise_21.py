import os

from flask import Flask, render_template
import psycopg2

app = Flask(__name__, template_folder=".", static_folder="static")

# Database connection parameters
dbname = os.environ.get("PGDATABASE", "hotel")
user = os.environ.get("PGUSER", "postgres")
password = os.environ.get("PGPASSWORD")
host = os.environ.get("PGHOST", "localhost")
port = os.environ.get("PGPORT", "5432")


@app.route("/")
def index():
    conn = psycopg2.connect(
        dbname=dbname,
        user=user,
        password=password,
        host=host,
        port=port,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT check_in_date, check_out_date, booker_name FROM "BookOrder"'
            )
            data = cur.fetchall()
    finally:
        conn.close()

    return render_template("exercise_21.html", data=data)


if __name__ == "__main__":
    app.run(port=5001, debug=True)
