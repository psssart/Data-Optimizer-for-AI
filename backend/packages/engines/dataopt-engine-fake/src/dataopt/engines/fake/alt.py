"""``python -m dataopt.engines.fake.alt``: the fake engine under the id ``fake-alt``."""

from dataopt.engine_sdk.worker import main
from dataopt.engines.fake.engine import AltFakeEngine

if __name__ == "__main__":
    main(AltFakeEngine())
