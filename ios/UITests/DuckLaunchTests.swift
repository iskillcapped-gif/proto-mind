import XCTest
import UIKit

@MainActor final class DuckLaunchTests: XCTestCase {
    override func setUpWithError() throws {
        #if !targetEnvironment(simulator)
        throw XCTSkip("UI checks use a temporary simulator only.")
        #endif
        continueAfterFailure = false
    }

    #if PM_DUCK_LOOPBACK_QA && targetEnvironment(simulator)
    /// Opt-in. The fixture is only the disposable local host from scripts/duck_simulator_host.py.
    func testPairedChatMessage() throws {
        let app = XCUIApplication()
        app.launchArguments=["--duck-loopback", "-AppleLanguages", "(ru)", "-AppleLocale", "ru_UA"]
        app.launch()
        defer { app.terminate() }
        // A paired iPad hosts Duck immediately. A phone starts on the chat list.
        if UIDevice.current.userInterfaceIdiom == .phone {
            let open = app.buttons["openDuck"]
            XCTAssertTrue(open.waitForExistence(timeout: 8))
            open.tap()
        }
        let write = app.buttons["Написать"]
        XCTAssertTrue(write.waitForExistence(timeout: 12))
        XCTAssertTrue(app.buttons["Duck QA"].exists)
        write.tap()
        let input = app.descendants(matching: .any)["duck.message"]
        XCTAssertTrue(input.waitForExistence(timeout: 3))
        input.tap()
        input.typeText("Duck test message")
        let send = app.buttons["Отправить в выбранный чат"]
        XCTAssertTrue(send.isEnabled)
        send.tap()
        XCTAssertTrue(app.staticTexts["duck.reply"].waitForExistence(timeout: 20))
        XCTAssertTrue(app.buttons["Скрыть ответ"].exists)
        app.buttons["duck.expandReply"].tap()
        XCTAssertTrue(app.staticTexts["duck.replyText"].waitForExistence(timeout: 5))
        app.buttons["duck.collapseReply"].tap()
        let dismiss = app.buttons["Скрыть ответ"]
        XCTAssertTrue(dismiss.waitForExistence(timeout: 5))
        dismiss.tap()
        XCTAssertTrue(app.staticTexts["duck.reply"].waitForNonExistence(timeout: 4))
        app.buttons["Вернуться к чатам"].tap()
        XCTAssertTrue(app.buttons["openDuck"].waitForExistence(timeout: 4))
    }
    #endif

    func testAnticsMenuAndWake() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--duck-preview", "-AppleLanguages", "(ru)", "-AppleLocale", "ru_UA"]
        app.launch()
        defer { app.terminate() }
        let pet = app.buttons["duck.pet"]
        XCTAssertTrue(pet.waitForExistence(timeout: 12))
        app.buttons["Спать"].tap()
        XCTAssertTrue(app.buttons["Разбудить"].waitForExistence(timeout: 4))
        app.buttons["duck.options"].tap()
        let actions = app.descendants(matching: .any)["Утиные дела"]
        XCTAssertTrue(actions.waitForExistence(timeout: 4))
        actions.tap()
        let shrimp = app.descendants(matching: .any)["Поймать креветку"]
        XCTAssertTrue(shrimp.waitForExistence(timeout: 4))
        shrimp.tap()
        let preview = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "Поймать креветку"), object: pet)
        XCTAssertEqual(XCTWaiter.wait(for: [preview], timeout: 4), .completed)
        XCTAssertTrue(app.buttons["Спать"].exists)
        let sample = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        sample.name = "Duck antics"
        sample.lifetime = .keepAlways
        add(sample)
        pet.tap()
        XCTAssertTrue(app.buttons["Спать"].exists)
    }

    func testHolidayHatAndTurnAround() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--duck-preview", "-AppleLanguages", "(ru)", "-AppleLocale", "ru_UA"]
        app.launch()
        defer { app.terminate() }
        let pet = app.buttons["duck.pet"]
        XCTAssertTrue(pet.waitForExistence(timeout: 12))
        func menu() {
            app.buttons["duck.options"].tap()
            let antics = app.descendants(matching: .any)["Утиные дела"]
            XCTAssertTrue(antics.waitForExistence(timeout: 4))
            antics.tap()
        }
        menu()
        let hat = app.descendants(matching: .any)["Новогодняя шапка"]
        XCTAssertTrue(hat.waitForExistence(timeout: 4))
        hat.tap()
        menu()
        XCTAssertTrue(hat.waitForExistence(timeout: 4))
        hat.tap()
        menu()
        let skate = app.descendants(matching: .any)["Прокатиться на скейте"]
        XCTAssertTrue(skate.waitForExistence(timeout: 4))
        skate.tap()
        let ride = XCTNSPredicateExpectation(predicate: NSPredicate(format:"value == %@", "Прокатиться на скейте"), object: pet)
        XCTAssertEqual(XCTWaiter.wait(for: [ride], timeout: 4), .completed)
        let boardSample = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        boardSample.name = "Duck skateboard"
        boardSample.lifetime = .keepAlways
        add(boardSample)
        menu()
        let tail = app.descendants(matching: .any)["Показать хвостик"]
        XCTAssertTrue(tail.waitForExistence(timeout: 4))
        tail.tap()
        let cue = XCTNSPredicateExpectation(predicate: NSPredicate(format:"value == %@", "Показать хвостик"), object: pet)
        XCTAssertEqual(XCTWaiter.wait(for: [cue], timeout: 4), .completed)
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = "Duck turn"
        shot.lifetime = .keepAlways
        add(shot)
    }

    func testTouchAndNightSequence() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--duck-preview", "-AppleLanguages", "(ru)", "-AppleLocale", "ru_UA"]
        app.launch()
        let initial = XCUIDevice.shared.orientation
        defer {
            XCUIDevice.shared.orientation = initial.isLandscape ? initial : .portrait
            app.terminate()
        }
        let pet = app.buttons["duck.pet"]
        XCTAssertTrue(pet.waitForExistence(timeout: 12))
        XCUIDevice.shared.orientation = .landscapeRight
        let night = app.buttons["Ещё один проект"]
        XCTAssertTrue(night.waitForExistence(timeout: 8))
        let start = pet.coordinate(withNormalizedOffset: CGVector(dx: 0.19, dy: 0.33))
        let end = pet.coordinate(withNormalizedOffset: CGVector(dx: 0.83, dy: 0.51))
        start.press(forDuration: 0.25, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.38)
        XCTAssertTrue(night.exists)
        pet.tap()
        XCTAssertTrue(night.exists)
        night.tap()
        XCTAssertTrue(night.waitForNonExistence(timeout: 3))
        // Full natural duration, with the controls returning on their own.
        XCTAssertTrue(night.waitForExistence(timeout: 17))
        let wake = app.buttons["Разбудить"]
        XCTAssertTrue(wake.exists)
        wake.tap()
        XCTAssertTrue(app.buttons["Спать"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.buttons["Вернуться к чатам"].exists)
    }

    func testStandaloneNightAtLandscapeAndReturn() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--duck-preview", "-AppleLanguages", "(ru)", "-AppleLocale", "ru_UA"]
        app.launch()
        let close = app.buttons["Вернуться к чатам"]
        XCTAssertTrue(close.waitForExistence(timeout: 12))
        let initial = XCUIDevice.shared.orientation
        defer {
            XCUIDevice.shared.orientation = initial.isLandscape ? initial : .portrait
            app.terminate()
        }
        XCUIDevice.shared.orientation = .landscapeRight
        XCTAssertTrue(app.buttons["Ещё один проект"].waitForExistence(timeout: 8))
        XCTAssertGreaterThan(app.frame.width, app.frame.height)
        app.buttons["Ещё один проект"].tap()
        let pet = app.buttons["duck.pet"]
        XCTAssertTrue(pet.waitForExistence(timeout: 6))
        let shown = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "Брат… Мы же договорились спать."), object: pet)
        XCTAssertEqual(XCTWaiter.wait(for: [shown], timeout: 8), .completed)
        XCTAssertFalse(close.exists)
        let sample = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        sample.name = "Duck landscape"
        sample.lifetime = .keepAlways
        add(sample)
        pet.tap()
        XCTAssertTrue(close.waitForExistence(timeout: 4))
        app.buttons["Разбудить"].tap()
        XCTAssertTrue(app.buttons["Спать"].waitForExistence(timeout: 4))
        app.buttons["Спрятать кнопки"].tap()
        XCTAssertTrue(close.waitForNonExistence(timeout: 4))
        // The user hid the controls after dismissing the night scene.
        // Keep checking through the scene's original ten-second deadline.
        let revealed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true"), object: close)
        revealed.isInverted = true
        XCTAssertEqual(XCTWaiter.wait(for: [revealed], timeout: 8), .completed)
        pet.tap()
        XCTAssertTrue(close.waitForExistence(timeout: 4))
        close.tap()
        XCTAssertTrue(app.buttons["openDuck"].waitForExistence(timeout: 6))
        app.buttons["openDuck"].tap()
        XCTAssertTrue(close.waitForExistence(timeout: 6))
    }
}
