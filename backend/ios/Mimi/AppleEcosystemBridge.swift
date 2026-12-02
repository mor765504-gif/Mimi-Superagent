import Contacts
import CoreLocation
import EventKit
import Foundation
import LocalAuthentication
import MapKit
import QuickLook
import Security
import UIKit
import Vision
import WebKit

#if canImport(ActivityKit)
import ActivityKit
#endif

#if canImport(AppIntents)
import AppIntents
#endif

// MARK: - Canonical Apple Ecosystem Policy & Capability Status

public enum AppleEcosystemStatus: String, Codable, Sendable {
    case nativeReady = "NATIVE_READY"
    case userConsentRequired = "USER_CONSENT_REQUIRED"
    case waitAppleDeveloperProgram = "WAIT_APPLE_DEVELOPER_PROGRAM"
    case deferredOptional = "DEFERRED_OPTIONAL"
    case cancelledDuplicateMapProcurement = "CANCELLED_DUPLICATE_MAP_PROCUREMENT"
}

public enum AppleEcosystemCapability: String, CaseIterable, Codable, Sendable {
    // Locally wireable / native-ready
    case mapkitNative = "mapkit_native"
    case quickLook = "quick_look"
    case visionOCR = "vision_ocr"
    case coreLocation = "core_location"
    case eventkitCalendar = "eventkit_calendar"
    case contacts = "contacts"
    case localAuthentication = "local_authentication"
    case keychainVault = "keychain_vault"
    case activityKit = "activity_kit"
    case appIntents = "app_intents"

    // Credential-gated / external-dependency (fail closed until Apple Developer Program credentials)
    case mapkitJS = "mapkit_js"
    case appleMapsServerAPI = "apple_maps_server_api"
    case weatherkit = "weatherkit"
    case apns = "apns"
    case xcodeCloud = "xcode_cloud"
    case developerID = "developer_id"
    case testflight = "testflight"

    // Explicitly deferred optional capabilities
    case cloudkit = "cloudkit"
    case foundationModels = "foundation_models"
    case homekit = "homekit"
}

public enum AppleEcosystemError: Error, LocalizedError, Equatable {
    case userConsentRequired(capability: AppleEcosystemCapability)
    case osPermissionDenied(capability: AppleEcosystemCapability, detail: String)
    case waitAppleDeveloperProgram(capability: AppleEcosystemCapability)
    case invalidInput(String)
    case executionFailed(String)

    public var statusCode: String {
        switch self {
        case .userConsentRequired, .osPermissionDenied:
            return AppleEcosystemStatus.userConsentRequired.rawValue
        case .waitAppleDeveloperProgram:
            return AppleEcosystemStatus.waitAppleDeveloperProgram.rawValue
        case .invalidInput:
            return "INVALID_INPUT"
        case .executionFailed:
            return "EXECUTION_FAILED"
        }
    }

    public var errorDescription: String? {
        switch self {
        case .userConsentRequired(let cap):
            return "User consent is required before accessing \(cap.rawValue)."
        case .osPermissionDenied(let cap, let detail):
            return "OS authorization denied or restricted for \(cap.rawValue): \(detail)."
        case .waitAppleDeveloperProgram(let cap):
            return "\(cap.rawValue) requires Apple Developer Program credentials (WAIT_APPLE_DEVELOPER_PROGRAM)."
        case .invalidInput(let reason):
            return "Invalid input: \(reason)."
        case .executionFailed(let reason):
            return "Apple native adapter failed: \(reason)."
        }
    }
}

// MARK: - Explicit User Consent Guard

public protocol AppleConsentChecking: Sendable {
    func isConsentGranted(for capability: AppleEcosystemCapability) -> Bool
    func requireConsent(for capability: AppleEcosystemCapability) throws
}

public final class AppleConsentGuard: AppleConsentChecking, @unchecked Sendable {
    private let lock = NSLock()
    private var grantedCapabilities: Set<AppleEcosystemCapability> = []

    public init(initialConsents: Set<AppleEcosystemCapability> = []) {
        self.grantedCapabilities = initialConsents
    }

    public func setConsent(_ granted: Bool, for capability: AppleEcosystemCapability) {
        lock.lock()
        defer { lock.unlock() }
        if granted {
            grantedCapabilities.insert(capability)
        } else {
            grantedCapabilities.remove(capability)
        }
    }

    public func isConsentGranted(for capability: AppleEcosystemCapability) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return grantedCapabilities.contains(capability)
    }

    public func requireConsent(for capability: AppleEcosystemCapability) throws {
        guard isConsentGranted(for: capability) else {
            throw AppleEcosystemError.userConsentRequired(capability: capability)
        }
    }
}

// MARK: - 1. MapKit (Sole First-Version Map Provider: apple_maps)

public struct AppleMapPlaceResult: Codable, Equatable, Sendable {
    public let name: String
    public let address: String
    public let latitude: Double
    public let longitude: Double
    public let provider: String
    public let useCase: String
}

public struct AppleMapRouteResult: Codable, Equatable, Sendable {
    public let name: String
    public let distanceMeters: Double
    public let expectedTravelTimeSeconds: Double
    public let provider: String
    public let useCase: String
}

public final class AppleMapKitNativeHook: @unchecked Sendable {
    public static let soleMapProvider = "apple_maps"
    public static let cancelledDuplicateProviders = [
        "google_maps": AppleEcosystemStatus.cancelledDuplicateMapProcurement.rawValue,
        "tencent_maps": AppleEcosystemStatus.cancelledDuplicateMapProcurement.rawValue,
        "custom_map_database": AppleEcosystemStatus.cancelledDuplicateMapProcurement.rawValue,
    ]

    public init() {}

    public func searchPlaces(
        query: String,
        regionCenter: CLLocationCoordinate2D? = nil,
        useCase: String = "general"
    ) async throws -> [AppleMapPlaceResult] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw AppleEcosystemError.invalidInput("Map search query must not be empty")
        }

        let request = MKLocalSearch.Request()
        request.naturalLanguageQuery = trimmed
        if let center = regionCenter, CLLocationCoordinate2DIsValid(center) {
            request.region = MKCoordinateRegion(
                center: center,
                latitudinalMeters: 5_000,
                longitudinalMeters: 5_000
            )
        }

        let search = MKLocalSearch(request: request)
        let response = try await search.start()
        return response.mapItems.map { item in
            let coord = item.placemark.coordinate
            let formatted = [
                item.placemark.thoroughfare,
                item.placemark.locality,
                item.placemark.administrativeArea,
                item.placemark.country,
            ]
            .compactMap { $0 }
            .joined(separator: ", ")

            return AppleMapPlaceResult(
                name: item.name ?? trimmed,
                address: formatted,
                latitude: coord.latitude,
                longitude: coord.longitude,
                provider: Self.soleMapProvider,
                useCase: useCase
            )
        }
    }

    public func calculateRoute(
        from origin: CLLocationCoordinate2D,
        to destination: CLLocationCoordinate2D,
        transportType: MKDirectionsTransportType = .automobile,
        useCase: String = "general"
    ) async throws -> [AppleMapRouteResult] {
        guard CLLocationCoordinate2DIsValid(origin), CLLocationCoordinate2DIsValid(destination) else {
            throw AppleEcosystemError.invalidInput("Valid origin and destination coordinates are required")
        }
        let request = MKDirections.Request()
        request.source = MKMapItem(placemark: MKPlacemark(coordinate: origin))
        request.destination = MKMapItem(placemark: MKPlacemark(coordinate: destination))
        request.transportType = transportType

        let directions = MKDirections(request: request)
        let response = try await directions.calculate()
        return response.routes.map { route in
            AppleMapRouteResult(
                name: route.name,
                distanceMeters: route.distance,
                expectedTravelTimeSeconds: route.expectedTravelTime,
                provider: Self.soleMapProvider,
                useCase: useCase
            )
        }
    }
}

// MARK: - 2. Core Location (Consent + OS Authorization Guarded)

public final class AppleCoreLocationHook: NSObject, CLLocationManagerDelegate, @unchecked Sendable {
    private let consentGuard: AppleConsentChecking
    private let manager: CLLocationManager
    private var continuation: CheckedContinuation<CLLocationCoordinate2D, Error>?

    public init(consentGuard: AppleConsentChecking, manager: CLLocationManager = CLLocationManager()) {
        self.consentGuard = consentGuard
        self.manager = manager
        super.init()
        self.manager.delegate = self
    }

    public func authorizationStatus() -> CLAuthorizationStatus {
        manager.authorizationStatus
    }

    public func requestCurrentCoordinate() async throws -> CLLocationCoordinate2D {
        try consentGuard.requireConsent(for: .coreLocation)
        let status = manager.authorizationStatus
        guard status == .authorizedWhenInUse || status == .authorizedAlways else {
            if status == .notDetermined {
                manager.requestWhenInUseAuthorization()
            }
            throw AppleEcosystemError.osPermissionDenied(
                capability: .coreLocation,
                detail: "CLAuthorizationStatus=\(status.rawValue)"
            )
        }
        return try await withCheckedThrowingContinuation { cont in
            self.continuation = cont
            self.manager.requestLocation()
        }
    }

    public func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let loc = locations.last else { return }
        continuation?.resume(returning: loc.coordinate)
        continuation = nil
    }

    public func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        continuation?.resume(throwing: AppleEcosystemError.executionFailed(error.localizedDescription))
        continuation = nil
    }
}

// MARK: - 3. Quick Look

public final class AppleQuickLookHook: @unchecked Sendable {
    public init() {}

    public func canPreview(fileURL: URL) -> Bool {
        guard fileURL.isFileURL else { return false }
        return QLPreviewController.canPreview(fileURL as NSURL)
    }

    public func validatedPreviewURL(_ fileURL: URL) throws -> URL {
        guard fileURL.isFileURL else {
            throw AppleEcosystemError.invalidInput("Quick Look requires a local file URL")
        }
        guard FileManager.default.fileExists(atPath: fileURL.path) else {
            throw AppleEcosystemError.invalidInput("Preview file does not exist")
        }
        return fileURL
    }
}

// MARK: - 4. Vision OCR

public struct AppleVisionOCRResult: Codable, Equatable, Sendable {
    public let fullText: String
    public let lines: [String]
}

public final class AppleVisionOCRHook: @unchecked Sendable {
    public init() {}

    public func recognizeText(
        imageData: Data,
        recognitionLanguages: [String] = ["zh-Hans", "en-US"]
    ) async throws -> AppleVisionOCRResult {
        guard let uiImage = UIImage(data: imageData), let cgImage = uiImage.cgImage else {
            throw AppleEcosystemError.invalidInput("Unable to decode image data for Vision OCR")
        }
        return try await withCheckedThrowingContinuation { continuation in
            let request = VNRecognizeTextRequest { req, error in
                if let error = error {
                    continuation.resume(throwing: AppleEcosystemError.executionFailed(error.localizedDescription))
                    return
                }
                let observations = (req.results as? [VNRecognizedTextObservation]) ?? []
                let lines = observations.compactMap { $0.topCandidates(1).first?.string }
                continuation.resume(returning: AppleVisionOCRResult(
                    fullText: lines.joined(separator: "\n"),
                    lines: lines
                ))
            }
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = true
            request.recognitionLanguages = recognitionLanguages

            let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    try handler.perform([request])
                } catch {
                    continuation.resume(throwing: AppleEcosystemError.executionFailed(error.localizedDescription))
                }
            }
        }
    }
}

// MARK: - 5. EventKit (Explicit User-Consent Gated)

public struct AppleCalendarEventSummary: Codable, Equatable, Sendable {
    public let identifier: String
    public let title: String
    public let startDate: Date
    public let endDate: Date
    public let isAllDay: Bool
}

public final class AppleEventKitHook: @unchecked Sendable {
    private let consentGuard: AppleConsentChecking
    private let store: EKEventStore

    public init(consentGuard: AppleConsentChecking, store: EKEventStore = EKEventStore()) {
        self.consentGuard = consentGuard
        self.store = store
    }

    public func fetchUpcomingEvents(from startDate: Date = Date(), daysAhead: Int = 7) async throws -> [AppleCalendarEventSummary] {
        try consentGuard.requireConsent(for: .eventkitCalendar)

        let status = EKEventStore.authorizationStatus(for: .event)
        if #available(iOS 17.0, *) {
            if status != .fullAccess && status != .writeOnly {
                let granted = try await store.requestFullAccessToEvents()
                guard granted else {
                    throw AppleEcosystemError.osPermissionDenied(
                        capability: .eventkitCalendar,
                        detail: "EventKit full access denied"
                    )
                }
            }
        } else {
            guard status == .authorized else {
                throw AppleEcosystemError.osPermissionDenied(
                    capability: .eventkitCalendar,
                    detail: "EKAuthorizationStatus=\(status.rawValue)"
                )
            }
        }

        let safeDays = max(1, min(90, daysAhead))
        let endDate = Calendar.current.date(byAdding: .day, value: safeDays, to: startDate) ?? startDate
        let predicate = store.predicateForEvents(withStart: startDate, end: endDate, calendars: nil)
        return store.events(matching: predicate).map { event in
            AppleCalendarEventSummary(
                identifier: event.eventIdentifier ?? "",
                title: event.title ?? "",
                startDate: event.startDate,
                endDate: event.endDate,
                isAllDay: event.isAllDay
            )
        }
    }
}

// MARK: - 6. Contacts (Explicit User-Consent Gated)

public struct AppleContactSummary: Codable, Equatable, Sendable {
    public let identifier: String
    public let givenName: String
    public let familyName: String
}

public final class AppleContactsHook: @unchecked Sendable {
    private let consentGuard: AppleConsentChecking
    private let store: CNContactStore

    public init(consentGuard: AppleConsentChecking, store: CNContactStore = CNContactStore()) {
        self.consentGuard = consentGuard
        self.store = store
    }

    public func searchContacts(matching query: String, limit: Int = 20) async throws -> [AppleContactSummary] {
        try consentGuard.requireConsent(for: .contacts)

        let status = CNContactStore.authorizationStatus(for: .contacts)
        if status != .authorized {
            let granted = try await store.requestAccess(for: .contacts)
            guard granted else {
                throw AppleEcosystemError.osPermissionDenied(
                    capability: .contacts,
                    detail: "Contacts authorization denied"
                )
            }
        }

        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw AppleEcosystemError.invalidInput("Contact search query must not be empty")
        }

        let keys: [CNKeyDescriptor] = [
            CNContactIdentifierKey as CNKeyDescriptor,
            CNContactGivenNameKey as CNKeyDescriptor,
            CNContactFamilyNameKey as CNKeyDescriptor,
        ]
        let predicate = CNContact.predicateForContacts(matchingName: trimmed)
        let matches = try store.unifiedContacts(matching: predicate, keysToFetch: keys)
        return matches.prefix(max(1, min(100, limit))).map { contact in
            AppleContactSummary(
                identifier: contact.identifier,
                givenName: contact.givenName,
                familyName: contact.familyName
            )
        }
    }
}

// MARK: - 7. LocalAuthentication (MGRS Approval Gate)

public final class AppleLocalAuthMGRSHook: @unchecked Sendable {
    public init() {}

    public func authenticateForMGRSApproval(reason: String) async throws -> Bool {
        let trimmedReason = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedReason.isEmpty else {
            throw AppleEcosystemError.invalidInput("MGRS approval reason must not be empty")
        }

        let context = LAContext()
        var authError: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &authError) else {
            throw AppleEcosystemError.executionFailed(
                authError?.localizedDescription ?? "Device owner authentication unavailable"
            )
        }

        return try await withCheckedThrowingContinuation { continuation in
            context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: trimmedReason) { success, error in
                if let error = error {
                    continuation.resume(throwing: AppleEcosystemError.executionFailed(error.localizedDescription))
                    return
                }
                continuation.resume(returning: success)
            }
        }
    }
}

// MARK: - 8. Keychain Bridged to Mimi Vault

public final class AppleKeychainVaultBridge: @unchecked Sendable {
    private let service: String

    public init(service: String = "com.mimi.ios.vault") {
        self.service = service
    }

    public func storeSecret(_ secret: String, account: String) throws {
        guard !account.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let data = secret.data(using: .utf8) else {
            throw AppleEcosystemError.invalidInput("Valid account and UTF-8 secret required")
        }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        var attrs = query
        attrs[kSecValueData as String] = data
        attrs[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(attrs as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw AppleEcosystemError.executionFailed("Keychain store failed with OSStatus \(status)")
        }
    }

    public func loadSecret(account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else {
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    public func deleteSecret(account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}

// MARK: - 9. ActivityKit (Delivery / Ride / Task Progress)

public enum MimiLiveActivityType: String, Codable, Sendable {
    case delivery
    case ride
    case task
}

public struct MimiLiveActivityPayload: Codable, Equatable, Sendable {
    public let activityID: String
    public let activityType: MimiLiveActivityType
    public let title: String
    public let status: String
    public let subtitle: String?
    public let progress: Double?
    public let etaSeconds: Int?
    public let apnsPushStatus: String
}

#if canImport(ActivityKit)
@available(iOS 16.1, *)
public struct MimiProgressActivityAttributes: ActivityAttributes {
    public struct ContentState: Codable, Hashable {
        public var title: String
        public var status: String
        public var subtitle: String?
        public var progress: Double?
        public var etaSeconds: Int?

        public init(
            title: String,
            status: String,
            subtitle: String? = nil,
            progress: Double? = nil,
            etaSeconds: Int? = nil
        ) {
            self.title = title
            self.status = status
            self.subtitle = subtitle
            self.progress = progress
            self.etaSeconds = etaSeconds
        }
    }

    public var activityID: String
    public var activityType: String

    public init(activityID: String, activityType: String) {
        self.activityID = activityID
        self.activityType = activityType
    }
}
#endif

public final class AppleActivityKitHook: @unchecked Sendable {
    public init() {}

    public func buildLocalPayload(
        activityID: String,
        activityType: MimiLiveActivityType,
        title: String,
        status: String,
        subtitle: String? = nil,
        progress: Double? = nil,
        etaSeconds: Int? = nil
    ) throws -> MimiLiveActivityPayload {
        guard !activityID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !status.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw AppleEcosystemError.invalidInput("activityID, title, and status are required")
        }
        if let p = progress, (!p.isFinite || p < 0.0 || p > 1.0) {
            throw AppleEcosystemError.invalidInput("progress must be within [0.0, 1.0]")
        }
        return MimiLiveActivityPayload(
            activityID: activityID,
            activityType: activityType,
            title: title,
            status: status,
            subtitle: subtitle,
            progress: progress,
            etaSeconds: etaSeconds,
            apnsPushStatus: AppleEcosystemStatus.waitAppleDeveloperProgram.rawValue
        )
    }

    @available(iOS 16.1, *)
    public func areActivitiesEnabled() -> Bool {
        #if canImport(ActivityKit)
        return ActivityAuthorizationInfo().areActivitiesEnabled
        #else
        return false
        #endif
    }

    @available(iOS 16.1, *)
    @discardableResult
    public func startLocalActivity(payload: MimiLiveActivityPayload) throws -> String {
        #if canImport(ActivityKit)
        guard ActivityAuthorizationInfo().areActivitiesEnabled else {
            throw AppleEcosystemError.executionFailed("Live Activities are disabled by the user or OS")
        }
        let attributes = MimiProgressActivityAttributes(
            activityID: payload.activityID,
            activityType: payload.activityType.rawValue
        )
        let state = MimiProgressActivityAttributes.ContentState(
            title: payload.title,
            status: payload.status,
            subtitle: payload.subtitle,
            progress: payload.progress,
            etaSeconds: payload.etaSeconds
        )
        let activity = try Activity<MimiProgressActivityAttributes>.request(
            attributes: attributes,
            content: .init(state: state, staleDate: nil),
            pushType: nil
        )
        return activity.id
        #else
        throw AppleEcosystemError.executionFailed("ActivityKit unavailable on this target")
        #endif
    }
}

// MARK: - 10. App Intents (Shortcuts / System Entry)

#if canImport(AppIntents)
@available(iOS 16.0, *)
public struct MimiRunTaskIntent: AppIntent {
    public static var title: LocalizedStringResource = "Ask Mimi"
    public static var description = IntentDescription("Send a prompt or task directly into Mimi.")
    public static var openAppWhenRun: Bool = true

    @Parameter(title: "Prompt")
    public var prompt: String

    public init() {
        self.prompt = ""
    }

    public init(prompt: String) {
        self.prompt = prompt
    }

    public func perform() async throws -> some IntentResult {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw AppleEcosystemError.invalidInput("App Intent prompt must not be empty")
        }
        NotificationCenter.default.post(
            name: Notification.Name("com.mimi.ios.appIntentPrompt"),
            object: nil,
            userInfo: ["prompt": trimmed]
        )
        return .result()
    }
}
#endif

public final class AppleAppIntentsHook: @unchecked Sendable {
    public init() {}

    public func supportedShortcuts() -> [[String: String]] {
        [
            [
                "identifier": "com.mimi.ios.intent.ask",
                "title": "Ask Mimi",
                "status": AppleEcosystemStatus.nativeReady.rawValue,
            ]
        ]
    }
}

// MARK: - Unified Coordinator & WebView Script Bridge

public final class AppleEcosystemBridge: NSObject, WKScriptMessageHandler, @unchecked Sendable {
    public static let messageHandlerName = "mimiAppleEcosystem"

    public let consentGuard: AppleConsentGuard
    public let mapKit: AppleMapKitNativeHook
    public let coreLocation: AppleCoreLocationHook
    public let quickLook: AppleQuickLookHook
    public let visionOCR: AppleVisionOCRHook
    public let eventKit: AppleEventKitHook
    public let contacts: AppleContactsHook
    public let localAuth: AppleLocalAuthMGRSHook
    public let keychainVault: AppleKeychainVaultBridge
    public let activityKit: AppleActivityKitHook
    public let appIntents: AppleAppIntentsHook

    public init(consentGuard: AppleConsentGuard = AppleConsentGuard()) {
        self.consentGuard = consentGuard
        self.mapKit = AppleMapKitNativeHook()
        self.coreLocation = AppleCoreLocationHook(consentGuard: consentGuard)
        self.quickLook = AppleQuickLookHook()
        self.visionOCR = AppleVisionOCRHook()
        self.eventKit = AppleEventKitHook(consentGuard: consentGuard)
        self.contacts = AppleContactsHook(consentGuard: consentGuard)
        self.localAuth = AppleLocalAuthMGRSHook()
        self.keychainVault = AppleKeychainVaultBridge()
        self.activityKit = AppleActivityKitHook()
        self.appIntents = AppleAppIntentsHook()
        super.init()
    }

    public func capabilityMatrixSnapshot() -> [String: String] {
        var result: [String: String] = [:]
        for cap in AppleEcosystemCapability.allCases {
            switch cap {
            case .mapkitNative, .quickLook, .visionOCR, .localAuthentication,
                 .keychainVault, .activityKit, .appIntents:
                result[cap.rawValue] = AppleEcosystemStatus.nativeReady.rawValue
            case .coreLocation, .eventkitCalendar, .contacts:
                result[cap.rawValue] = consentGuard.isConsentGranted(for: cap)
                    ? AppleEcosystemStatus.nativeReady.rawValue
                    : AppleEcosystemStatus.userConsentRequired.rawValue
            case .mapkitJS, .appleMapsServerAPI, .weatherkit, .apns,
                 .xcodeCloud, .developerID, .testflight:
                result[cap.rawValue] = AppleEcosystemStatus.waitAppleDeveloperProgram.rawValue
            case .cloudkit, .foundationModels, .homekit:
                result[cap.rawValue] = AppleEcosystemStatus.deferredOptional.rawValue
            }
        }
        return result
    }

    public func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard message.name == Self.messageHandlerName,
              message.frameInfo.isMainFrame,
              let body = message.body as? [String: Any],
              let op = body["op"] as? String else {
            return
        }

        if op == "setConsent",
           let rawCap = body["capability"] as? String,
           let cap = AppleEcosystemCapability(rawValue: rawCap),
           let granted = body["granted"] as? Bool {
            consentGuard.setConsent(granted, for: cap)
        }
    }
}
