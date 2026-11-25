from app_factory import create_app
from extensions import db  # Retain the existing model import path.


app = create_app()

if __name__ == "__main__":
    app.run(port=5000)
