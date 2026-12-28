"""Tests for the database setup, including upgrading an older database."""

import sqlite3

from data_agent import conversations, db, projects, workspace


def test_an_old_database_gets_the_new_column(work):
    """A database made before projects existed has no project_id column."""
    old = sqlite3.connect(workspace.ROOT / "conversations.sqlite")
    old.execute(
        "CREATE TABLE conversations "
        "(id TEXT PRIMARY KEY, created REAL NOT NULL, history TEXT NOT NULL, turns TEXT NOT NULL)"
    )
    old.execute("INSERT INTO conversations VALUES ('abc', 1.0, '[]', '[]')")
    old.commit()
    old.close()

    [loaded] = conversations.load_all()  # connects, which migrates

    assert loaded.id == "abc"
    assert loaded.project_id is None


def test_connecting_twice_is_harmless(work):
    db.connect().close()
    db.connect().close()


def test_an_old_projects_table_gets_the_industry_column(work):
    old = sqlite3.connect(workspace.ROOT / "conversations.sqlite")
    old.execute(
        "CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
        "instructions TEXT NOT NULL DEFAULT '', created REAL NOT NULL)"
    )
    old.execute("INSERT INTO projects VALUES ('p1', 'Old', '', 1.0)")
    old.commit()
    old.close()

    [project] = projects.list_all()  # connects, which migrates

    assert (project.name, project.industry) == ("Old", None)
