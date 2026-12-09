from datetime import datetime
from threading import Lock
from time import monotonic

import requests
from flask import Flask, render_template


app = Flask(__name__, template_folder=".")

# 台灣彩券首頁載入最新開獎結果時使用的公開端點。
RESULTS_URL = "https://api.taiwanlottery.com/TLCAPIWeB/Lottery/LastNumber"
POWER_LOTTO_CODE = 5134
CACHE_SECONDS = 300

result_lock = Lock()
cached_draw = None
cache_expires_at = 0


def get_power_lotto_numbers():
    response = requests.get(RESULTS_URL, timeout=8)
    response.raise_for_status()
    payload = response.json()

    if payload["rtCode"] != 0:
        raise ValueError("The lottery data source returned an error.")

    draws = payload["content"]["lastNumberList"]
    draw = next((item for item in draws if item["gameCode"] == POWER_LOTTO_CODE), None)
    if draw is None:
        raise ValueError("The latest Power Lotto draw is missing.")

    numbers = draw["lotNumber"]
    if (
        len(numbers) != 7
        or any(type(number) is not int for number in numbers)
        or any(not 1 <= number <= 38 for number in numbers[:6])
        or len(set(numbers[:6])) != 6
        or not 1 <= numbers[6] <= 8
    ):
        raise ValueError("The Power Lotto draw contains invalid numbers.")

    return {
        "period": draw["period"],
        "date": datetime.fromisoformat(draw["drawDate"]).date().isoformat(),
        "first_area": [f"{number:02d}" for number in sorted(numbers[:6])],
        "second_area": f"{numbers[6]:02d}",
    }


@app.route("/")
def index():
    global cached_draw, cache_expires_at

    with result_lock:
        try:
            if monotonic() >= cache_expires_at:
                cached_draw = get_power_lotto_numbers()
                cache_expires_at = monotonic() + CACHE_SECONDS
        except (requests.RequestException, KeyError, TypeError, ValueError) as error:
            app.logger.warning("Unable to load Power Lotto results: %s", error)
            return render_template("taiwan_lottery.html", draw=None), 503

        draw = cached_draw

    return render_template("taiwan_lottery.html", draw=draw)


if __name__ == "__main__":
    app.run(port=5001)
