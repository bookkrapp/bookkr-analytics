from bookr_analyst.masking import mask_obj


def test_traveller_and_booking_reference_keys_are_redacted():
    card = {"pnr": "ABC123", "passengerName": "A B", "travellerName": "A", "travelerName": "A", "guestName": "A",
            "leadGuest": {"x": 1}, "contactName": "A", "airline": "IndiGo"}
    out = mask_obj(card)
    assert out["airline"] == "IndiGo"
    assert all(out[k] == "[redacted]" for k in card if k != "airline")


def test_bare_name_is_kept_so_hotel_and_airline_names_survive():
    assert mask_obj({"hotel": {"name": "Taj Palace"}, "airline": {"name": "Air India"}}) == {
        "hotel": {"name": "Taj Palace"}, "airline": {"name": "Air India"}}
