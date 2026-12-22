import os

# Tests must never write to a real database named in .env. A variable set here,
# even to nothing, is not replaced when the app loads .env.
os.environ["DATABASE_URL"] = ""
