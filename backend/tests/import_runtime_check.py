import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from app.database import Base, get_db  # noqa: E402
from app.main import app
from test_api_security import ASGIClient  # noqa: E402


def main() -> None:
    with TemporaryDirectory(prefix="molidock-runtime-check-") as temporary:
        database_path = Path(temporary) / "runtime.sqlite"
        engine = create_engine(f"sqlite:///{database_path.as_posix()}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=engine)
        sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)

        def override_get_db():
            session = sessions()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        try:
            with ASGIClient() as client:
                health = client.get("/health")
                print(f"health_status={health.status_code}")

                email = "runtime-check@example.com"
                password = "runtime-check-password"
                register = client.post(
                    "/auth/register",
                    json_body={"email": email, "password": password, "full_name": "Runtime Check"},
                )
                print(f"register_status={register.status_code}")

                token = client.post("/auth/token", data={"username": email, "password": password})
                print(f"token_status={token.status_code}")

                if token.status_code == 200:
                    access_token = token.json()["access_token"]
                    me = client.get("/auth/me", headers={"Authorization": f"Bearer {access_token}"})
                    print(f"me_status={me.status_code}")
        finally:
            app.dependency_overrides.pop(get_db, None)
            engine.dispose()


if __name__ == "__main__":
    main()
