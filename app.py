import logging
import os
import threading
from datetime import datetime

from flask import Flask, jsonify, render_template, request
from models import Player, db
from scrapers import run_scrape

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///fantasy_baseball.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db.init_app(app)

with app.app_context():
    db.create_all()
    # Add new columns to existing DB without losing data
    for col_sql in [
        "ALTER TABLE players ADD COLUMN level VARCHAR(20)",
    ]:
        try:
            db.session.execute(db.text(col_sql))
            db.session.commit()
        except Exception:
            db.session.rollback()

# Track scrape state
scrape_state = {"status": "idle", "count": 0, "error": None}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    last_updated = None
    with app.app_context():
        latest = Player.query.order_by(Player.last_updated.desc()).first()
        if latest and latest.last_updated:
            last_updated = latest.last_updated.strftime("%B %d, %Y at %I:%M %p UTC")
    return render_template("index.html", last_updated=last_updated)


@app.route("/api/players")
def get_players():
    player_type = request.args.get("type")  # batter, pitcher, or None (all)
    prospect_only = request.args.get("prospects") == "1"

    q = Player.query
    if prospect_only:
        q = q.filter(Player.is_prospect == True)
    elif player_type == "pitcher":
        from sqlalchemy import or_
        q = q.filter(Player.player_type == "pitcher").filter(
            or_(Player.position.like("%SP%"), Player.position.like("%RP%"))
        )
    elif player_type:
        q = q.filter(Player.player_type == player_type)

    if prospect_only:
        players = q.order_by(
            Player.prospect_rank.is_(None),
            Player.prospect_rank,
        ).all()
    else:
        players = q.order_by(
            Player.overall_rank.is_(None),
            Player.overall_rank,
            Player.adp.is_(None),
            Player.adp,
        ).all()

    return jsonify([p.to_dict() for p in players])


@app.route("/api/scrape", methods=["POST"])
def trigger_scrape():
    if scrape_state["status"] == "running":
        return jsonify({"status": "running"})

    scrape_state["status"] = "running"
    scrape_state["error"] = None

    def do_scrape():
        try:
            logging.info("Starting scrape...")
            players_data = run_scrape()
            now = datetime.utcnow()

            with app.app_context():
                Player.query.delete()
                db.session.commit()

                for p in players_data:
                    player = Player(
                        name=p["name"],
                        team=p.get("team", ""),
                        position=p.get("position", ""),
                        player_type=p.get("player_type", "batter"),
                        is_prospect=p.get("is_prospect", False),
                        overall_rank=p.get("overall_rank"),
                        adp=p.get("adp"),
                        prospect_rank=p.get("prospect_rank"),
                        prospect_eta=p.get("prospect_eta"),
                        level=p.get("level"),
                        hr=p.get("hr"),
                        rbi=p.get("rbi"),
                        runs=p.get("runs"),
                        sb=p.get("sb"),
                        ops=p.get("ops"),
                        batter_war=p.get("batter_war"),
                        k=p.get("k"),
                        k_per_9=p.get("k_per_9"),
                        qs=p.get("qs"),
                        saves_holds=p.get("saves_holds"),
                        era=p.get("era"),
                        pitcher_war=p.get("pitcher_war"),
                        last_updated=now,
                    )
                    db.session.add(player)

                db.session.commit()

            scrape_state["count"] = len(players_data)
            scrape_state["status"] = "done"
            logging.info(f"Scrape complete: {len(players_data)} players saved.")

        except Exception as e:
            logging.exception("Scrape failed")
            scrape_state["status"] = "error"
            scrape_state["error"] = str(e)

    threading.Thread(target=do_scrape, daemon=True).start()
    return jsonify({"status": "started"})


@app.route("/api/scrape/status")
def scrape_status():
    return jsonify(scrape_state)


@app.route("/api/import", methods=["POST"])
def import_players():
    secret = os.environ.get("IMPORT_SECRET", "")
    if secret and request.headers.get("X-Import-Secret") != secret:
        return jsonify({"status": "error", "message": "Unauthorized"}), 401

    players_data = request.get_json()
    if not players_data:
        return jsonify({"status": "error", "message": "No data"}), 400

    append = request.args.get("append") == "1"
    now = datetime.utcnow()
    with app.app_context():
        if not append:
            Player.query.delete()
            db.session.commit()
        for p in players_data:
            player = Player(
                name=p["name"],
                team=p.get("team", ""),
                position=p.get("position", ""),
                player_type=p.get("player_type", "batter"),
                is_prospect=p.get("is_prospect", False),
                overall_rank=p.get("overall_rank"),
                adp=p.get("adp"),
                prospect_rank=p.get("prospect_rank"),
                prospect_eta=p.get("prospect_eta"),
                level=p.get("level"),
                hr=p.get("hr"),
                rbi=p.get("rbi"),
                runs=p.get("runs"),
                sb=p.get("sb"),
                ops=p.get("ops"),
                batter_war=p.get("batter_war"),
                k=p.get("k"),
                k_per_9=p.get("k_per_9"),
                qs=p.get("qs"),
                saves_holds=p.get("saves_holds"),
                era=p.get("era"),
                pitcher_war=p.get("pitcher_war"),
                last_updated=now,
            )
            db.session.add(player)
        db.session.commit()

    logging.info(f"Import complete: {len(players_data)} players loaded.")
    return jsonify({"status": "success", "count": len(players_data)})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
