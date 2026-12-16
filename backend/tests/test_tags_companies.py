from portfolyzer.tags import load_company_groups, load_tags


def test_company_groups(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("instruments: {}\ncompanies:\n  Example Holdings: [US0000TEST11, US0000TEST29]\n"
                 "  Sample Semi: [TW0000TEST05, US0000TEST11]\n  Bad: [nope]\n  Empty: []\n")
    groups, problems = load_company_groups(p)
    # Sample Semi repeats an ISIN of an earlier group: the whole group is skipped, not half-merged.
    assert groups == {"US0000TEST11": "Example Holdings", "US0000TEST29": "Example Holdings"}
    assert any("Sample Semi" in x and "more than one company group" in x and "skipped" in x for x in problems)
    assert any("Bad" in x and "ISIN" in x for x in problems) and any("Empty" in x for x in problems)


def test_no_groups_section(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("instruments: {}\n")
    assert load_company_groups(p) == ({}, [])
    assert load_company_groups(tmp_path / "missing.yaml") == ({}, [])


def test_company_groups_not_a_mapping(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("instruments: {}\ncompanies: [a, b]\n")
    groups, problems = load_company_groups(p)
    assert groups == {} and any("mapping" in x for x in problems)


def test_proxy_lookthrough_tag(tmp_path):
    url = "https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/IE00TEST0043/"
    p = tmp_path / "i.yaml"
    p.write_text(f"instruments:\n  IE00TEST0035: {{asset_class: equity, region: us, exposure_currency: USD, "
                 f"lookthrough: {{issuer: xtrackers, url: '{url}', file_isin: IE00TEST0043, label: Example 100}}}}\n"
                 f"  IE00TEST0050: {{asset_class: equity, region: us, exposure_currency: USD, "
                 f"lookthrough: {{issuer: xtrackers, url: '{url}', file_isin: bad, colour: red}}}}\n")
    tags, problems = load_tags(p)
    assert tags["IE00TEST0035"].lookthrough["file_isin"] == "IE00TEST0043" and tags["IE00TEST0035"].fund
    assert "IE00TEST0050" not in tags and any("file_isin" in x and "unknown keys" in x for x in problems)


def test_example_file_is_valid():
    from pathlib import Path

    example = Path(__file__).resolve().parents[2] / "config" / "instruments.example.yaml"
    tags, tag_problems = load_tags(example)
    groups, group_problems = load_company_groups(example)
    assert tag_problems == [] and group_problems == []
    assert groups, "the example should show a companies: group"
    assert any((t.lookthrough or {}).get("issuer") == "xtrackers" for t in tags.values())


def test_group_with_one_invalid_isin_is_skipped_whole(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("instruments: {}\ncompanies:\n  Typo Group: [US0000TEST11, US0000TES29]\n"
                 "  Good: [US0000TEST37, US0000TEST45, US0000TEST37]\n")
    groups, problems = load_company_groups(p)
    assert groups == {"US0000TEST37": "Good", "US0000TEST45": "Good"}  # a repeat inside one group is harmless
    assert len(problems) == 1 and "Typo Group" in problems[0] and "US0000TES29" in problems[0] and "skipped" in problems[0]
