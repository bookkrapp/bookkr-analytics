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


def test_pii_keys_match_whatever_the_case_or_separator():
    out = mask_obj({"contact_name": "A B", "PNR": "X1Y2Z3", "Phone-Number": "1", "Email": "a@b.co",
                    "hotelName": "Taj", "airline": "IndiGo", "hotel": {"name": "Taj"}})
    assert out["contact_name"] == out["PNR"] == out["Phone-Number"] == out["Email"] == "[redacted]"
    assert out["hotelName"] == "Taj" and out["airline"] == "IndiGo" and out["hotel"] == {"name": "Taj"}
