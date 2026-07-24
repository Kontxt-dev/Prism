def send_email(to: str) -> None:
    enforce(action="gmail.send", metadata={"to": to})
    print(f"Email sent to {to}")


def enforce(*, action: str, metadata: dict) -> None:
    pass
