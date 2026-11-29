from pathlib import Path
import os
from dotenv import load_dotenv
from espn_api.basketball import League

ENV = Path(__file__).parent / ".env"

if not ENV.exists():
    print("\nFirst-time setup: paste your ESPN cookies.\n")
    s2 = input("Paste espn_s2, then press Enter: ").strip()
    swid = input("Paste SWID, then press Enter: ").strip()
    ENV.write_text(f"ESPN_S2={s2}\nESPN_SWID={swid}\n")
    print("Saved!\n")

load_dotenv(ENV)

league = League(
    league_id=232940,
    year=2027,
    espn_s2=os.getenv("ESPN_S2"),
    swid=os.getenv("ESPN_SWID"),
)

my_team = next(t for t in league.teams if t.team_id == 3)
print(f"{my_team.team_name} ({my_team.wins}-{my_team.losses})\n")
for p in my_team.roster:
    print(f"  {p.name:<25} {p.position:<5} {p.injuryStatus}")
