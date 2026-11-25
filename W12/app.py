from flask import Flask, render_template

app = Flask(__name__)


@app.route('/')
def home():
    profile = {
        "name": "Web Studio",
        "bio": "嗨！我正在學習網頁程式設計。我喜歡用 HTML 和 CSS 把想法做成網頁，再用 JavaScript 加上互動。這週我開始用 Flask 做動態網頁。",
        "skills": ["HTML", "CSS", "JavaScript", "Python", "Flask"],
        "project_name": "森林樹洞番茄鐘",
        "project_description": "我的期中作品。可以挑選動物夥伴、設定倒數時間，陪自己專心完成手上的事。",
        "portfolio_url": "https://mchang51.github.io/webclass/",
    }
    return render_template('index.html', profile=profile)


if __name__ == '__main__':
    app.run(port=5001)
