"""How a chosen theatre name is matched to provider venues (search/monitor path).

These assert the existing, unchanged matching rule used for both discovered and
catalogue-added theatres: distinctive word tokens of the preferred name must all
appear in the venue name. Matching is name-based, so it works for a BookMyShow
or a District venue equally, and genuinely different branches stay distinct.
"""

from seatfinder.filters import theatre_matches
from seatfinder.preferences import TheatrePreference


def test_catalogue_name_matches_provider_branch_variant():
    pref = TheatrePreference(name="Kamala Cinemas")
    # A District/BMS show listing with a branch suffix still matches the name.
    assert theatre_matches("Kamala Cinemas: Vadapalani", pref) is True
    assert theatre_matches("Kamala Cinemas, Chennai", pref) is True


def test_different_branches_with_similar_names_stay_distinct():
    omr = TheatrePreference(name="AGS Cinemas OMR")
    assert theatre_matches("AGS Cinemas OMR: Navlur", omr) is True
    # A different AGS branch must NOT match the OMR preference.
    assert theatre_matches("AGS Cinemas T. Nagar", omr) is False


def test_matching_is_word_based_not_substring():
    pref = TheatrePreference(name="Ega Cinemas")
    assert theatre_matches("Ega Cinemas", pref) is True
    # "Egatoor" is a different word, not a substring match.
    assert theatre_matches("Egatoor Talkies", pref) is False


def test_aliases_are_honoured():
    pref = TheatrePreference(name="Rohini", aliases=["Rohini Silver Screens"])
    assert theatre_matches("Rohini Silver Screens: Koyambedu", pref) is True
