"""Seeds of tests/care_model.py. More: pytest --care-seeds=100:200"""

import care_model

# Appends with only_new, and a raw table with upsert.
DEFAULT = (109, 208)


def pytest_generate_tests(metafunc):
    if "seed" in metafunc.fixturenames:
        wanted = metafunc.config.getoption("care_seeds")
        seeds = range(*map(int, wanted.split(":"))) if wanted else DEFAULT
        metafunc.parametrize("seed", seeds)


def test_random_loads_and_care_lose_nothing(tmp_path, seed):
    care_model.run(seed, 35, tmp_path)
