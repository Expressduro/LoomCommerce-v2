"""Playwright End-to-End Learning Journey Test across Customer Origin (3000) and Admin Origin (3001)."""

from __future__ import annotations

import os
import re

import pytest
from playwright.sync_api import expect, sync_playwright

WEB_URL = os.environ.get("WEB_ORIGIN", "http://localhost:3000")
ADMIN_URL = os.environ.get("ADMIN_ORIGIN", "http://localhost:3001")


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_E2E") != "1",
    reason="Set RUN_LIVE_E2E=1 when API (8000), Web (3000), and Admin (3001) are running.",
)
def test_learning_journey_two_origins_end_to_end():
    real = os.environ.get("RETAILER_TEST") == "1"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="msedge",
            headless=True,
            args=[
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
                "--mute-audio",
                *(
                    ["--use-file-for-fake-audio-capture=" + os.environ["VOICE_WAV"]]
                    if os.environ.get("VOICE_WAV")
                    else []
                ),
            ],
        )
        customer_page = browser.new_page()
        admin_page = browser.new_page()

        # 1. Customer logs in on localhost:3000
        customer_page.goto(WEB_URL)
        expect(customer_page.locator("#email")).to_have_value("priya@loom.demo")
        if folder := os.environ.get("LOOM_SCREENSHOTS"):
            customer_page.screenshot(path=folder + "/Storefront.png")
        customer_page.get_by_role("button", name="Sign in to Storefront").click()
        expect(customer_page.get_by_text("Shopping Concierge")).to_be_visible(timeout=15000)

        if real and os.environ.get("VOICE_WAV"):
            microphone = customer_page.get_by_role("button", name="Speak via microphone")
            expect(microphone).to_be_visible()
            expect(microphone).to_have_attribute("title", re.compile("transcribed locally"))
        if real:
            customer_page.get_by_label("Ask a shopping or policy question").fill(
                "can you get me t-shirts under 2000 ?"
            )
            customer_page.get_by_role("button", name="Send", exact=True).click()
            expect(customer_page.get_by_text(re.compile(r"^Search results"))).to_be_visible(
                timeout=25000
            )
            link = customer_page.get_by_role("link", name="View at Snitch").first
            expect(link).to_be_visible(timeout=24000)
            expect(link).to_have_attribute(
                "href", re.compile(r"^https://www\.snitch\.co\.in/products/")
            )
            card = link.locator("..")
            assert card.locator("img").evaluate(
                "async img=>{await img.decode();return img.naturalWidth>0}"
            )
            assert int(re.search(r"₹([0-9,]+)", card.inner_text())[1].replace(",", "")) < 2000
            if folder:
                customer_page.screenshot(path=folder + "/T-shirts.png", full_page=True)
            customer_page.get_by_role("button", name="New chat", exact=True).click()
            expect(
                customer_page.get_by_text("Started a new conversation.", exact=False)
            ).to_be_visible()

            def search_card(page, query, seller):
                page.get_by_label("Ask a shopping or policy question").fill(query)
                page.get_by_role("button", name="Send", exact=True).click()
                expect(page.get_by_text(re.compile(r"^Search results"))).to_be_visible(
                    timeout=25000
                )
                link = page.get_by_role(
                    "link", name=re.compile("View at (" + seller + ")", re.I)
                ).first
                expect(link).to_be_visible(timeout=7000)
                assert link.get_attribute("href").startswith("https://")
                return link.locator("..")

            for phrase, seller, label in [
                ("can u help me buy a bag under 5000 ?", "Safari|uppercase", "BagRequest"),
                ("can you help me buy a sneakers ?", "Campus Shoes", "SneakerRequest"),
            ]:
                product = search_card(customer_page, phrase, seller)
                if label == "BagRequest":
                    assert (
                        int(re.search(r"₹([0-9,]+)", product.inner_text())[1].replace(",", ""))
                        < 5000
                    )
                if folder:
                    customer_page.screenshot(path=folder + "/" + label + ".png", full_page=True)
                customer_page.get_by_role("button", name="New chat", exact=True).click()
            for term, cap, sellers in [
                ("bags", 3500, "Safari|uppercase"),
                ("books", 500, "Crossword|BooksTech"),
                ("electronics", 3000, "boAt|Portronics"),
                ("clothes", 3000, "Nobero|Snitch"),
                ("shoes", 3000, "Campus Shoes"),
                ("bottles", 3000, "Borosil"),
            ]:
                listing = search_card(customer_page, f"Show {term} under ₹{cap}", sellers)
                assert int(re.search(r"₹([0-9,]+)", listing.inner_text())[1].replace(",", "")) < cap
                assert listing.locator("img").evaluate(
                    "async img=>{await img.decode();return img.naturalWidth>0}"
                )
                if folder:
                    customer_page.screenshot(path=folder + "/" + term + ".png", full_page=True)
                customer_page.get_by_role("button", name="New chat", exact=True).click()
            customer_page.get_by_label("Ask a shopping or policy question").fill(
                "How do I compare two products?"
            )
            customer_page.get_by_role("button", name="Send", exact=True).click()
            expect(customer_page.get_by_text("General checklist", exact=False)).to_be_visible()
            customer_page.get_by_role("button", name="New chat", exact=True).click()
        # Search white sneakers under ₹3,000
        customer_page.get_by_label("Ask a shopping or policy question").fill(
            "Show white sneakers under ₹3,000"
        )
        customer_page.get_by_role("button", name="Send").click()
        expect(
            customer_page.locator("div.rounded-xl").get_by_role("button", name="Select").first
        ).to_be_visible(timeout=20000)

        if real:
            card = customer_page.get_by_role("button", name="Select", exact=True).first.locator(
                "../.."
            )
            expect(
                card.get_by_text(re.compile(r"^(Available|Saved price · Check stock)$"))
            ).to_be_visible()
            learned_url = card.get_by_role("link").get_attribute("href")
            photo = card.locator("img")
            photo.scroll_into_view_if_needed()
            expect(photo).to_have_attribute("src", re.compile("https://cdn.shopify.com/"))
            assert photo.evaluate("async img=>{await img.decode();return img.naturalWidth>0}")
            assert (
                card.get_by_role("link")
                .get_attribute("href")
                .startswith("https://www.campusshoes.com/products/")
            )
        # Ask exchange + pickup fee -> honest fallback
        field_runner = customer_page.locator(
            "div.rounded-xl", has_text="Field Runner White Sneakers"
        )
        if field_runner.count() > 0:
            field_runner.get_by_role("button", name="Select").first.click()
            expected_seller_phrase = "Northline Footwear"
        else:
            customer_page.locator("div.rounded-xl").get_by_role(
                "button", name="Select"
            ).first.click()
            expected_seller_phrase = "this seller"

        customer_page.get_by_label("Ask a shopping or policy question").fill(
            "If the size doesn't fit, can I exchange it, and who pays for pickup?"
        )
        customer_page.get_by_role("button", name="Send").click()
        expect(customer_page.get_by_text("passed it to our team").first).to_be_visible(
            timeout=15000
        )

        if folder:
            customer_page.screenshot(path=folder + "/Unanswered.png", full_page=True)
        # 2. Admin logs in on separate origin localhost:3001
        admin_page.goto(ADMIN_URL)
        admin_page.get_by_role("button", name="Sign in to Admin Console").click()
        expect(admin_page.get_by_text("Loom Governance Console")).to_be_visible(timeout=15000)

        admin_page.get_by_text(
            "If the size doesn't fit, can I exchange it, and who pays for pickup?", exact=True
        ).locator("..").filter(
            has=admin_page.get_by_role("button", name="Inspect & Resolve")
        ).get_by_role("button", name="Inspect & Resolve").click()
        admin_page.get_by_text("Recent conversation", exact=False).click()
        expect(
            admin_page.locator("details[open]").get_by_text("Show white sneakers", exact=False)
        ).to_be_visible()
        admin_page.get_by_text("Recent conversation", exact=False).click()
        admin_page.get_by_label("Answer for shoppers").fill(
            "Campus Shoes arranges pickup for exchanges. Keep the shoes unused with tags, original packaging and invoice. Confirm any pickup fee with the seller."
            if real
            else f"Size exchanges are accepted within 14 days of delivery; pickup is free for {expected_seller_phrase}."
        )
        with admin_page.expect_response("**/api/admin/v1/clusters/*/resolve") as created:
            admin_page.get_by_role("button", name="Check answer").click()
        assert created.value.ok
        lesson_id = created.value.json()["knowledge_entry_id"]
        expect(admin_page.get_by_text("All checks passed")).to_be_visible(timeout=15000)
        if folder:
            admin_page.screenshot(path=folder + "/Review.png", full_page=True)
        admin_page.get_by_role("button", name="Publish answer").click()

        expect(admin_page.get_by_text("is now ACTIVE", exact=False)).to_be_visible()
        # 3. Customer asks in Hinglish and gets verified policy answer (window + pickup fee + citation)
        customer_page.get_by_label("Ask a shopping or policy question").fill(
            "Shoe chota nikla toh badal sakte hain? Extra paisa lagega?"
        )
        customer_page.get_by_role("button", name="Send").click()
        expect(
            customer_page.get_by_text(
                re.compile("Campus Shoes arranges" if real else r"14\s*(days?|din)", re.I)
            ).last
        ).to_be_visible(timeout=15000)
        expect(
            customer_page.get_by_text(
                re.compile(
                    "Confirm any pickup fee"
                    if real
                    else r"(free|muft|extra paisa nahi|koi extra|no extra)",
                    re.I,
                )
            ).last
        ).to_be_visible(timeout=15000)
        expect(customer_page.get_by_text("Reviewed answer", exact=False).last).to_be_visible(
            timeout=15000
        )
        expect(customer_page.get_by_text(f"K:{lesson_id}", exact=False)).to_have_count(0)

        assert customer_page.locator("img").evaluate_all("imgs => imgs.every(i=>i.naturalWidth>0)")
        if folder:
            customer_page.screenshot(path=folder + "/Concierge.png", full_page=True)
        customer_page.get_by_label("Ask a shopping or policy question").fill(
            "Can I exchange these shoes if they do not fit?"
        )
        with customer_page.expect_response("**/api/v1/voice/utterance") as reply:
            customer_page.get_by_role("button", name="Run voice transcript").click()
        assert reply.value.ok
        assert ("Campus Shoes arranges" if real else "14 days") in reply.value.json()["reply"], (
            reply.value.json()["reply"]
        )
        assert lesson_id in reply.value.json()["knowledge_ids_used"], reply.value.json()["reply"]
        if real and os.environ.get("VOICE_WAV"):
            customer_page.get_by_role("button", name="Speak via microphone").click(timeout=8000)
            customer_page.wait_for_timeout(3650)
            with customer_page.expect_response("**/api/v1/voice/utterance") as mic:
                customer_page.get_by_role("button", name="Stop voice recording").click()
            assert mic.value.ok
            import json

            stages = [json.loads(line) for line in mic.value.text().splitlines()]
            assert [e["type"] for e in stages] == [
                "transcript",
                "progress",
                "progress",
                "answer",
                "done",
            ]
            assert all(e["message"] for e in stages[1:3])
            recorded = stages[-1]["data"]
            assert (
                stages[0]["text"] == recorded["transcript"]
                and stages[-2]["text"] == recorded["reply"]
            )
            print(
                "Spoken test",
                recorded["stt_provider"],
                recorded["transcript"],
                recorded["asr_confidence"],
            )
            assert (
                recorded["stt_provider"] == "vosk-local-en"
                and "exchange" in recorded["transcript"].lower()
            ), recorded["transcript"]
            assert recorded["asr_confidence"] >= 0.65
            assert "Campus Shoes arranges" in recorded["reply"]
            if folder:
                customer_page.screenshot(path=folder + "/Spoken.png", full_page=True)
        if real:
            customer_page.get_by_label("Ask a shopping or policy question").fill(
                "Show white sneakers under ₹10"
            )
            customer_page.get_by_role("button", name="Send", exact=True).click()
            expect(customer_page.get_by_text("No matching items", exact=False)).to_be_visible(
                timeout=15000
            )
            if folder:
                customer_page.screenshot(path=folder + "/NoResults.png", full_page=True)
            fresh = browser.new_page()
            fresh.goto(WEB_URL)
            fresh.get_by_role("button", name="Sign in to Storefront").click()
            other = search_card(fresh, "Show books under ₹500", "Crossword|BooksTech")
            other.get_by_role("button", name="Ask about this").click()

            def voice_ask(question):
                fresh.get_by_label("Ask a shopping or policy question").fill(question)
                with fresh.expect_response("**/api/v1/voice/utterance") as response:
                    fresh.get_by_role("button", name="Run voice transcript").click()
                assert response.value.ok
                return response.value.json()

            exchange = "Can I exchange these shoes if they do not fit?"
            assert not voice_ask(exchange)["knowledge_ids_used"]
            fresh.get_by_role("button", name="New chat", exact=True).click()
            same = search_card(fresh, "Show white sneakers under ₹3,000", "Campus Shoes")
            assert same.get_by_role("link").get_attribute("href") == learned_url
            same.get_by_role("button", name="Ask about this").click()
            assert "Campus Shoes arranges" in voice_ask(exchange)["reply"]
            assert not voice_ask("Is there a warranty?")["knowledge_ids_used"]
            admin_page.get_by_text("Knowledge base", exact=False).first.click()
            admin_page.get_by_role("button", name="Rollback").first.click()
            expect(admin_page.get_by_text("Rolled back #", exact=False)).to_be_visible()
            after = voice_ask(exchange)
            assert not after["knowledge_ids_used"] and "passed it to our team" in after["reply"]
            if folder:
                admin_page.screenshot(path=folder + "/Rollback.png", full_page=True)
        browser.close()


@pytest.mark.skipif(os.environ.get("RUN_LIVE_E2E") != "1", reason="Requires both portals")
def test_role_redirects_and_independent_logout():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.goto(WEB_URL)
        expect(page.locator("#email")).to_have_value("priya@loom.demo")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#email").fill("admin@loom.demo")
        page.locator("#password").fill("admin-demo-pass-2026")
        page.get_by_role("button", name="Sign in to Storefront").click()
        page.wait_for_url(ADMIN_URL + "/")
        expect(page.get_by_text("Loom Governance Console")).to_be_visible()
        page.get_by_role("button", name="Sign out").click()
        expect(page.locator("#a-email")).to_have_value("admin@loom.demo")
        page.locator("#a-email").fill("priya@loom.demo")
        page.locator("#a-pass").fill("shopper-demo-pass-2026")
        page.get_by_role("button", name="Sign in to Admin Console").click()
        page.wait_for_url(WEB_URL + "/")
        expect(page.get_by_text("Shopping Concierge")).to_be_visible()
        staff = context.new_page()
        staff.goto(ADMIN_URL)
        staff.get_by_role("button", name="Sign in to Admin Console").click()
        expect(staff.get_by_text("Loom Governance Console")).to_be_visible()
        page.reload()
        expect(page.get_by_text("Shopping Concierge")).to_be_visible()
        page.get_by_role("button", name="Sign out").click()
        expect(page.locator("#email")).to_be_visible()
        staff.reload()
        expect(staff.get_by_text("Loom Governance Console")).to_be_visible()
        browser.close()


@pytest.mark.skipif(os.environ.get("RUN_LIVE_E2E") != "1", reason="Requires both portals")
def test_live_admin_routing():
    import json

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        staff = browser.new_page()
        staff.goto(ADMIN_URL)
        staff.get_by_role("button", name="Sign in to Admin Console").click()
        staff.get_by_text("Analytics", exact=True).first.click(timeout=15000)
        counter = staff.get_by_text("Unanswered turns", exact=True).first.locator("..")
        expect(counter).to_be_visible()
        before = int(counter.inner_text().splitlines()[-1])
        shop = browser.new_page()
        shop.goto(WEB_URL)
        shop.get_by_role("button", name="Sign in to Storefront").click()
        field = shop.get_by_label("Ask a shopping or policy question")

        def send(text, search=False):
            field.fill(text)
            with shop.expect_response("**/api/v1/chat/stream") as sent:
                shop.get_by_role("button", name="Send", exact=True).click()
            assert sent.value.status == 200, sent.value.status
            events = [
                json.loads(line[5:])
                for line in sent.value.text().splitlines()
                if line.startswith("data:")
            ]
            assert events[-1]["type"] == "done", events
            assert any(e["type"] == "progress" for e in events)
            if not search:
                assert all(e.get("tool") != "search_products" for e in events)
            assert (
                "".join(e["delta"] for e in events if e["type"] == "token")
                == events[-1]["turn"]["reply"]
            )
            return events[-1]["turn"]["reply"]

        assert "shop" in send("Can you build a website for me?")
        assert "payments" in send("pay for this with my card")
        for _ in range(2):
            assert "passed" in send("Does the store provide a gift wrap service for birthdays?")
        # The learning queue must update without feedback, a ticket, or a reload.
        staff.bring_to_front()
        expect(counter).to_contain_text(str(before + 2), timeout=16000)
        staff.get_by_role("button", name=re.compile("Needs answer", re.I)).first.click()
        expect(staff.get_by_text(re.compile("birthdays", re.I))).to_have_count(1, timeout=16000)
        question = "Can you build a website for me?"
        expect(staff.get_by_text(question, exact=True).first).to_be_visible()
        restricted = staff.get_by_text("Restricted actions", exact=False).first
        restricted.click()
        refusal = staff.get_by_text(re.compile("pay for this with my card", re.I)).first
        expect(refusal).to_be_visible()
        expect(refusal.get_by_role("button", name="Inspect & Resolve")).to_have_count(0)
        restricted.click()
        staff.get_by_text("Analytics", exact=True).first.click()
        shop.bring_to_front()
        shop.get_by_role("button", name="Hand off to human").last.click()
        expect(shop.get_by_text(re.compile("Added to the support queue"))).to_be_visible()
        staff.bring_to_front()
        expect(counter).to_contain_text(str(before + 2), timeout=16000)
        expect(staff.get_by_text("OUT OF SCOPE", exact=False).first).to_be_visible()
        expect(staff.get_by_text("POLICY REFUSAL", exact=False).first).to_be_visible()
        if folder := os.environ.get("LOOM_SCREENSHOTS"):
            staff.screenshot(path=folder + "/LiveAnalytics.png", full_page=True)
        staff.get_by_role("button", name=re.compile("Support & issues")).first.click()
        ticket = staff.get_by_role("article").filter(has_text="Human support").first
        expect(ticket).to_contain_text("birthdays", timeout=16000)
        expect(staff.get_by_text(re.compile("build a website", re.I)).first).to_be_visible()
        staff.get_by_role("button", name=re.compile("Needs answer", re.I)).first.click()
        expect(staff.get_by_text(re.compile("birthdays", re.I)).first).to_be_visible()
        staff.get_by_text(question, exact=True).first.locator("..").get_by_role(
            "button", name="Inspect & Resolve"
        ).click()
        staff.get_by_label("Answer for shoppers").fill(
            "I can help compare storefront software for your shop. Which features do you need?"
        )
        staff.get_by_role("button", name="Check answer").click()
        expect(staff.get_by_text("All checks passed")).to_be_visible(timeout=15000)
        staff.get_by_role("button", name="Publish answer").click()
        expect(staff.get_by_text("is now ACTIVE", exact=False)).to_be_visible(timeout=15000)
        shop.bring_to_front()
        assert "storefront software" in send(question)
        assert "payments" in send("pay for this with my card")
        assert "place orders" in send("Can you buy me a pizza?")
        assert "passed" in send("Can you make one?")
        expect(staff.get_by_text(re.compile("Can you make a pizza", re.I)).first).to_be_visible(
            timeout=4500
        )
        if os.environ.get("RETAILER_TEST") != "1":
            send("can you get me a wedding style kurta under 4000 ?", search=True)
            send("i want a silver colour one please", search=True)
            answer = send("can you try with red colour ?", search=True)
            assert "red wedding kurta" in answer and "4,000" in answer, answer
            expect(
                staff.get_by_text("red wedding kurta up to 3999", exact=True).first
            ).to_be_visible(timeout=6000)
            send("can you get me a shoe under 3000 ?", search=True)
            answer = send("so can u sort out the black colour and get it for me ?", search=True)
            assert "black so out" not in answer.lower()
            assert "Black" in answer and "₹" in answer, answer
            assert all(int(v.replace(",", "")) < 3000 for v in re.findall(r"₹([0-9,]+)", answer))
            assert "2,999" in send("what was my budget?")
            shop.get_by_role("button", name="Select", exact=True).last.click()
            order = "can you order this shoe for me ?"
            checkout = send(order)
            assert "No order was placed" in checkout and "http" not in checkout
            staff.bring_to_front()
            staff.get_by_role("button", name=re.compile("Needs answer", re.I)).first.click()
            expect(
                staff.get_by_role("region", name="Open action requests").get_by_text(
                    order, exact=True
                )
            ).to_be_visible(timeout=12000)
            card = staff.get_by_text(re.compile("Can you make a pizza", re.I)).first.locator("..")
            card.get_by_role("button", name="Inspect & Resolve").click()
            staff.get_by_label("Answer for shoppers").fill(
                "I can help you find pizzas to order yourself."
            )
            staff.get_by_role("button", name="Check answer").click()
            expect(staff.get_by_text("All checks passed")).to_be_visible(timeout=15000)
            staff.get_by_role("button", name="Publish answer").click()
            expect(staff.get_by_text("is now ACTIVE", exact=False)).to_be_visible(timeout=15000)
            shop.bring_to_front()
            send("Can you get me a sneaker shoe under 4,000 but above 2,000?", search=True)
            learned = send("can you cook a pizza for me ?")
            assert "find pizzas" in learned and "[K:" not in learned
            result = send("so get me some", search=True)
            assert (
                "pizza" in result.lower()
                and "sneaker" not in result.lower()
                and "3,999" not in result
            )
            shop.get_by_role("button", name="New chat", exact=True).click()
            send("show black shoes under 3000", search=True)
            shop.get_by_role("button", name="New chat", exact=True).click()
            assert "2,999" not in send("what was my budget?")
            shop.reload()
            shop.get_by_role("button", name="Chat history").click()
            shop.get_by_role("dialog").get_by_role(
                "button", name=re.compile("black shoes", re.I)
            ).first.click()
            expect(shop.get_by_text("Conversation restored.", exact=False)).to_be_visible()
            assert "2,999" in send("what was my budget?")
        browser.close()


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_E2E") != "1" or os.environ.get("RETAILER_TEST") == "1",
    reason="Local synthetic catalog only",
)
def test_review_search_strategy():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        staff, shop = browser.new_page(), browser.new_page()
        staff.goto(ADMIN_URL)
        staff.get_by_role("button", name="Sign in to Admin Console").click()
        expect(staff.get_by_text("Loom Governance Console")).to_be_visible(timeout=15000)
        shop.goto(WEB_URL)
        shop.get_by_role("button", name="Sign in to Storefront").click()

        def ask(q):
            shop.get_by_label("Ask a shopping or policy question").fill(q)
            with shop.expect_response("**/api/v1/chat/stream") as sent:
                shop.get_by_role("button", name="Send", exact=True).click()
            assert sent.value.status == 200
            return sent.value.text()

        prompt = "Find a desk for 172 cm under 9000"
        assert "passed" in ask(prompt)
        staff.bring_to_front()
        card = staff.get_by_text(re.compile("desk 172 cm", re.I)).first.locator("..")
        card.get_by_role("button", name="Inspect & Resolve").click(timeout=16000)
        staff.get_by_label("Teach a reusable search strategy").check()
        staff.locator("#ans-text").fill("Check height adjustment for users between 160 and 185 cm.")
        for label, value in {
            "Equivalent products": "desk, workstation",
            "Condition label": "user height",
            "Unit for numeric range": "cm",
            "Minimum (inclusive)": "160",
            "Maximum (inclusive)": "185",
            "Add these search terms": "adjustable",
            "Measurement to check": "height range",
            "Accepted measurement units": "cm",
        }.items():
            staff.get_by_label(label, exact=True).fill(value)
        staff.get_by_role("button", name="Check answer").click()
        expect(staff.get_by_text("All checks passed")).to_be_visible(timeout=15000)
        staff.get_by_role("button", name="Publish answer").click()
        expect(staff.get_by_text("is now ACTIVE", exact=False)).to_be_visible(timeout=15000)
        shop.bring_to_front()
        shop.get_by_role("button", name="New chat", exact=True).click()
        assert "unverified" in ask("show a workstation for 180 cm under 8500")
        expect(
            shop.get_by_text("Suitability for your user height", exact=False).first
        ).to_be_visible()
        assert "Suitability" not in ask("find a desk for 192 cm")
        browser.close()


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_E2E") != "1" or os.environ.get("RETAILER_TEST") == "1",
    reason="Synthetic catalog only",
)
def test_product_overview_queue_and_publish():
    import json

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        staff, shop = browser.new_page(), browser.new_page()
        staff.goto(ADMIN_URL)
        staff.get_by_role("button", name="Sign in to Admin Console").click()
        expect(staff.get_by_text("Loom Governance Console")).to_be_visible(timeout=15000)
        shop.goto(WEB_URL)
        shop.get_by_role("button", name="Sign in to Storefront").click()

        def ask(q):
            shop.get_by_label("Ask a shopping or policy question").fill(q)
            with shop.expect_response("**/api/v1/chat/stream") as sent:
                shop.get_by_role("button", name="Send", exact=True).click()
            assert sent.value.status == 200
            return next(
                e["turn"]["reply"]
                for line in sent.value.text().splitlines()
                if line.startswith("data:") and (e := json.loads(line[5:]))["type"] == "done"
            )

        ask("show black shoes under 3000")
        shop.get_by_role("button", name="Select", exact=True).first.click()
        question = "What are the qualities of this item?"
        assert "passed it to our team" in ask(question)
        assert "passed it to our team" in ask("List its key features")
        staff.bring_to_front()
        card = staff.get_by_text(question, exact=True).first.locator("..")
        card.get_by_role("button", name="Inspect & Resolve").click(timeout=15000)
        expect(staff.get_by_text("Only this product", exact=False)).to_be_visible()
        expect(staff.get_by_label("Product ID")).to_be_hidden()
        answer = "These shoes have a reinforced heel and a padded collar."
        staff.locator("#ans-text").fill(answer)
        staff.get_by_role("button", name="Check answer").click()
        expect(staff.get_by_text("All checks passed")).to_be_visible(timeout=15000)
        staff.get_by_role("button", name="Publish answer").click()
        expect(staff.get_by_text("is now ACTIVE", exact=False)).to_be_visible(timeout=15000)
        shop.bring_to_front()
        assert ask("What specifications does it have?") == answer
        assert answer not in ask("How much does it cost?")
        browser.close()


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_E2E") != "1" or os.environ.get("RETAILER_TEST") == "1",
    reason="Isolated staff workflow",
)
def test_review_window_in_browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        shop, staff = browser.new_page(), browser.new_page()
        shop.goto(WEB_URL)
        shop.get_by_role("button", name="Sign in to Storefront").click()
        staff.goto(ADMIN_URL)
        staff.get_by_role("button", name="Sign in to Admin Console").click()

        def ask(text):
            shop.get_by_label("Ask a shopping or policy question").fill(text)
            with shop.expect_response("**/api/v1/chat/stream") as sent:
                shop.get_by_role("button", name="Send", exact=True).click()
            assert sent.value.status == 200
            return sent.value.text()

        ask("Show white sneakers under 3000")
        shop.locator("div.rounded-xl", has_text="Field Runner White Sneakers").get_by_role(
            "button", name="Select", exact=True
        ).first.click()
        question = "How long do I have to return this item?"
        assert "passed it to our team" in ask(question)
        staff.bring_to_front()
        staff.get_by_text(question, exact=True).first.locator("..").get_by_role(
            "button", name="Inspect & Resolve"
        ).click(timeout=20000)
        staff.get_by_label("Check days since delivery").check()
        staff.locator("#ans-text").fill(
            "Returns are accepted within 14 days of delivery for unworn shoes."
        )
        staff.get_by_role("button", name="Check answer").click()
        expect(staff.get_by_text("All checks passed")).to_be_visible(timeout=20000)
        staff.get_by_role("button", name="Publish answer").click()
        expect(staff.get_by_text("is now ACTIVE", exact=False)).to_be_visible(timeout=20000)
        shop.bring_to_front()
        assert "outside the stated time window" in ask(
            "Can I return this? It was delivered 19 days ago."
        )
        expect(
            shop.get_by_text("Only the seller can confirm eligibility", exact=False).last
        ).to_be_visible()
        browser.close()


@pytest.mark.skipif(
    os.environ.get("LOOM_TEST_PAIRING") != "1"
    or os.environ.get("RUN_LIVE_E2E") != "1"
    or os.environ.get("RETAILER_TEST") == "1",
    reason="Disposable local demo account only",
)
def test_disposable_staff_pairing():
    from core.security import compute_totp

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        staff = browser.new_page()
        staff.goto(ADMIN_URL)
        login = staff.get_by_role("button", name="Sign in to Admin Console")
        login.click()
        with staff.expect_response("**/api/v1/auth/totp/setup") as setup:
            staff.get_by_role("button", name="MFA", exact=True).click()
        expect(staff.get_by_test_id("pair-code")).to_be_visible()
        secret = setup.value.json()["secret"]
        field = staff.get_by_label("Authenticator code", exact=True)
        verify = staff.get_by_role("button", name="Verify & enable")
        field.fill(str((int(compute_totp(secret)) + 1) % 1000000).zfill(6))
        verify.click()
        expect(staff.locator(".pair [role=alert]")).to_be_visible()
        code = compute_totp(secret)
        field.fill(code[:3] + " " + code[3:])
        verify.click()
        enabled = staff.get_by_role("button", name="MFA enabled")
        expect(enabled).to_be_disabled()
        staff.get_by_role("button", name="Sign out").click()
        staff.locator("#a-totp").fill(compute_totp(secret))
        login.click()
        expect(enabled).to_be_disabled()
        browser.close()
