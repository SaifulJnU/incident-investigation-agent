from incident_investigation_agent.domain.dependencies import (
    dependencies_for,
    dependency_lines,
    granted_dependencies,
    parse_dependencies,
)


def test_dependencies_come_from_company_settings_not_from_names():
    mapping = parse_dependencies("checkout-api=payments-api|catalog-api,payments-api=vault")
    assert dependencies_for(mapping, "checkout-api") == ("payments-api", "catalog-api")
    assert dependencies_for(mapping, "payments-api") == ("vault",)
    assert dependencies_for(mapping, "catalog-api") == ()
    assert dependency_lines(mapping, ("checkout-api", "payments-api")) == (
        "- checkout-api depends on payments-api, catalog-api.",
        "- payments-api depends on vault.",
    )
    assert dependency_lines(mapping, ("catalog-api",)) == ()


def test_a_caller_only_sees_dependencies_they_may_read():
    mapping = parse_dependencies("checkout-api=payments-api|secret-api")
    granted = granted_dependencies(mapping, lambda name: name in {"checkout-api", "payments-api"})
    assert granted == {"checkout-api": ["payments-api"]}
    assert granted_dependencies(mapping, lambda name: name == "secret-api") == {}


def test_parse_rejects_a_bad_pair():
    import pytest

    with pytest.raises(ValueError, match="owner=dependency"):
        parse_dependencies("checkout-api")
    with pytest.raises(ValueError, match="more than once"):
        parse_dependencies("checkout-api=payments-api,checkout-api=vault")
