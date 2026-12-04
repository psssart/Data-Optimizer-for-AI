from dataopt.engine_sdk.worker import main
from dataopt.engines.fake.engine import FakeEngine

if __name__ == "__main__":
    main(FakeEngine())
