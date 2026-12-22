"""Create a local-only demo configuration once."""

import os
from secrets import token_hex

password = token_hex(24)
with open(os.open(".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
    print(f"POSTGRES_PASSWORD={password}", file=out)
    print(
        f"DATABASE_URL=postgresql://tomato:{password}@127.0.0.1:55439/tomato", file=out
    )
    print(f"JWT_SECRET={token_hex(48)}", file=out)
    print("ENABLE_EVAL=true", file=out)
    print(f"PAYMENT_WEBHOOK_SECRET={token_hex(32)}", file=out)
