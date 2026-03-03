from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

db = SQLAlchemy()


class Player(db.Model):
    __tablename__ = "players"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    team = db.Column(db.String(50))
    position = db.Column(db.String(50))
    player_type = db.Column(db.String(20))  # batter or pitcher
    is_prospect = db.Column(db.Boolean, default=False)

    # Rankings & ADP
    overall_rank = db.Column(db.Integer)
    adp = db.Column(db.Float)
    prospect_rank = db.Column(db.Integer)
    prospect_eta = db.Column(db.String(20))
    level = db.Column(db.String(20))  # MiLB level: A, A+, AA, AAA, MLB, ROK

    # Batter projections
    hr = db.Column(db.Float)
    rbi = db.Column(db.Float)
    runs = db.Column(db.Float)
    sb = db.Column(db.Float)
    ops = db.Column(db.Float)
    batter_war = db.Column(db.Float)

    # Pitcher projections
    k = db.Column(db.Float)
    k_per_9 = db.Column(db.Float)
    qs = db.Column(db.Float)
    saves_holds = db.Column(db.Float)
    era = db.Column(db.Float)
    pitcher_war = db.Column(db.Float)

    last_updated = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "team": self.team or "",
            "position": self.position or "",
            "player_type": self.player_type or "",
            "is_prospect": self.is_prospect,
            "overall_rank": self.overall_rank,
            "adp": self.adp,
            "prospect_rank": self.prospect_rank,
            "prospect_eta": self.prospect_eta or "",
            "level": self.level or "",
            # Batter stats
            "hr": self.hr,
            "rbi": self.rbi,
            "runs": self.runs,
            "sb": self.sb,
            "ops": self.ops,
            "batter_war": self.batter_war,
            # Pitcher stats
            "k": self.k,
            "k_per_9": self.k_per_9,
            "qs": self.qs,
            "saves_holds": self.saves_holds,
            "era": self.era,
            "pitcher_war": self.pitcher_war,
            "last_updated": (
                self.last_updated.strftime("%Y-%m-%d %H:%M UTC")
                if self.last_updated
                else ""
            ),
        }
