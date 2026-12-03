import Contacts
import CoreLocation
import DeviceKit
import EventKit
import Foundation
import LocalAuthentication
import MapKit
import QuickLook
import Security
import SFSafeSymbols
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

enum AppleDevicePresentation {
    // DeviceKit's family classification also works for iPad simulators.
    static var symbol: SFSymbol { Device.current.isPad ? .ipad : .iphone }
}

// MARK: - 1. Native MapKit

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
    public static let provider = "apple_maps"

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
                provider: Self.provider,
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
                provider: Self.provider,
                useCase: useCase
            )
        }
    }

    private struct ResolvedPlace {
        let name: String
        let address: String
        let countryCode: String
        let coordinate: CLLocationCoordinate2D
    }

    private static func regionBucket(forCountryCode code: String) -> String {
        switch code.trimmingCharacters(in: .whitespacesAndNewlines).uppercased() {
        case "CN":
            return "cn_mainland"
        case "HK", "MO", "TW":
            return "hk_mo_tw"
        default:
            return "overseas"
        }
    }

    private static func formatAddress(from placemark: CLPlacemark) -> String {
        let rawParts = [
            placemark.thoroughfare,
            placemark.subThoroughfare,
            placemark.locality,
            placemark.administrativeArea,
            placemark.country,
        ]
        var seen = Set<String>()
        var parts: [String] = []
        for candidate in rawParts {
            guard let trimmed = candidate?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !trimmed.isEmpty,
                  !seen.contains(trimmed) else {
                continue
            }
            seen.insert(trimmed)
            parts.append(trimmed)
        }
        return parts.joined(separator: ", ")
    }

    static func canonicalAppleMapsURL(coordinate: CLLocationCoordinate2D, name: String) -> String {
        var components = URLComponents(string: "https://maps.apple.com/")
        var queryItems = [
            URLQueryItem(name: "ll", value: String(format: "%.6f,%.6f", coordinate.latitude, coordinate.longitude)),
        ]
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedName.isEmpty {
            queryItems.append(URLQueryItem(name: "q", value: trimmedName))
        }
        components?.queryItems = queryItems
        return components?.url?.absoluteString
            ?? "https://maps.apple.com/?ll=\(coordinate.latitude),\(coordinate.longitude)"
    }

    private func resolveCoordinateAndPlace(
        query: String?,
        lat: Double?,
        lng: Double?
    ) async throws -> ResolvedPlace {
        if let lat = lat, let lng = lng, lat.isFinite, lng.isFinite {
            let coord = CLLocationCoordinate2D(latitude: lat, longitude: lng)
            guard CLLocationCoordinate2DIsValid(coord) else {
                throw AppleEcosystemError.invalidInput("Invalid latitude or longitude")
            }
            let placemarks = try? await CLGeocoder().reverseGeocodeLocation(CLLocation(latitude: lat, longitude: lng))
            let pm = placemarks?.first
            let trimmedQuery = query?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let placeName = !trimmedQuery.isEmpty ? trimmedQuery : (pm?.name ?? "Pinned Location")
            return ResolvedPlace(
                name: placeName,
                address: pm.map(Self.formatAddress(from:)) ?? "",
                countryCode: pm?.isoCountryCode?.uppercased() ?? "",
                coordinate: coord
            )
        }

        let trimmed = (query ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw AppleEcosystemError.invalidInput("Map query or valid lat/lng coordinates are required")
        }

        // Geocode first so overseas queries (e.g. Tokyo Tower) avoid local-region MKLocalSearch bias.
        if let placemarks = try? await CLGeocoder().geocodeAddressString(trimmed),
           let pm = placemarks.first(where: { $0.location != nil && CLLocationCoordinate2DIsValid($0.location!.coordinate) }),
           let location = pm.location {
            return ResolvedPlace(
                name: pm.name ?? trimmed,
                address: Self.formatAddress(from: pm),
                countryCode: pm.isoCountryCode?.uppercased() ?? "",
                coordinate: location.coordinate
            )
        }

        let request = MKLocalSearch.Request()
        request.naturalLanguageQuery = trimmed
        let response = try await MKLocalSearch(request: request).start()
        guard let item = response.mapItems.first,
              CLLocationCoordinate2DIsValid(item.placemark.coordinate) else {
            throw AppleEcosystemError.executionFailed("No matching Apple Maps place found for '\(trimmed)'")
        }
        let pm = item.placemark
        return ResolvedPlace(
            name: item.name ?? pm.name ?? trimmed,
            address: Self.formatAddress(from: pm),
            countryCode: pm.isoCountryCode?.uppercased() ?? "",
            coordinate: pm.coordinate
        )
    }

    public func resolveAndSnapshot(
        query: String?,
        lat: Double?,
        lng: Double?,
        spanMeters: Double = 1400,
        width: Int = 640,
        height: Int = 360,
        mapType: String = "standard",
        darkMode: Bool = false
    ) async throws -> [String: Any] {
        let resolved = try await resolveCoordinateAndPlace(query: query, lat: lat, lng: lng)
        let safeSpan = max(120.0, min(500_000.0, spanMeters.isFinite ? spanMeters : 1400.0))
        let clampedWidth = max(240, min(960, width))
        let clampedHeight = max(180, min(720, height))

        let normalizedMapType: String
        let mkMapType: MKMapType
        switch mapType.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "hybrid":
            normalizedMapType = "hybrid"
            mkMapType = .hybrid
        case "satellite":
            normalizedMapType = "satellite"
            mkMapType = .satellite
        default:
            normalizedMapType = "standard"
            mkMapType = .standard
        }

        let options = MKMapSnapshotter.Options()
        options.region = MKCoordinateRegion(
            center: resolved.coordinate,
            latitudinalMeters: safeSpan,
            longitudinalMeters: safeSpan
        )
        options.size = CGSize(width: clampedWidth, height: clampedHeight)
        options.mapType = mkMapType
        #if canImport(UIKit)
        options.traitCollection = UITraitCollection(userInterfaceStyle: darkMode ? .dark : .light)
        #endif

        let snapshot = try await MKMapSnapshotter(options: options).start()

        #if canImport(UIKit)
        let format = UIGraphicsImageRendererFormat()
        format.scale = snapshot.image.scale
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: snapshot.image.size, format: format)
        let renderedImage = renderer.image { ctx in
            snapshot.image.draw(at: .zero)
            let pinPoint = snapshot.point(for: resolved.coordinate)
            let cg = ctx.cgContext

            cg.saveGState()
            cg.setShadow(
                offset: CGSize(width: 0, height: 2),
                blur: 4,
                color: UIColor.black.withAlphaComponent(0.35).cgColor
            )
            let haloRect = CGRect(x: pinPoint.x - 13, y: pinPoint.y - 13, width: 26, height: 26)
            UIColor.white.setFill()
            UIBezierPath(ovalIn: haloRect).fill()
            cg.restoreGState()

            let pinRect = CGRect(x: pinPoint.x - 9, y: pinPoint.y - 9, width: 18, height: 18)
            UIColor.systemRed.setFill()
            UIBezierPath(ovalIn: pinRect).fill()

            let coreRect = CGRect(x: pinPoint.x - 3.5, y: pinPoint.y - 3.5, width: 7, height: 7)
            UIColor.white.setFill()
            UIBezierPath(ovalIn: coreRect).fill()
        }
        guard let pngData = renderedImage.pngData() else {
            throw AppleEcosystemError.executionFailed("Failed to encode Apple Maps snapshot PNG")
        }
        let imageDataURL = "data:image/png;base64,\(pngData.base64EncodedString())"
        #else
        throw AppleEcosystemError.executionFailed("UIKit is unavailable for Apple Maps snapshot rendering")
        #endif

        let regionTag = Self.regionBucket(forCountryCode: resolved.countryCode)
        let mapURL = Self.canonicalAppleMapsURL(coordinate: resolved.coordinate, name: resolved.name)

        return [
            "ok": true,
            "provider": Self.provider,
            "provider_label": "Apple 地图",
            "name": resolved.name,
            "address": resolved.address,
            "country_code": resolved.countryCode,
            "region": regionTag,
            "lat": resolved.coordinate.latitude,
            "lng": resolved.coordinate.longitude,
            "span_meters": safeSpan,
            "map_type": normalizedMapType,
            "map_url": mapURL,
            "width": clampedWidth,
            "height": clampedHeight,
            "image_data_url": imageDataURL,
        ]
    }

    public func estimateRoute(
        originQuery: String? = nil,
        originLat: Double? = nil,
        originLng: Double? = nil,
        destinationQuery: String? = nil,
        destLat: Double? = nil,
        destLng: Double? = nil,
        transportType: String = "automobile",
        useCase: String = "general"
    ) async throws -> [String: Any] {
        let origin = try await resolveCoordinateAndPlace(query: originQuery, lat: originLat, lng: originLng)
        let destination = try await resolveCoordinateAndPlace(query: destinationQuery, lat: destLat, lng: destLng)

        let mkTransport: MKDirectionsTransportType
        switch transportType.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "walking":
            mkTransport = .walking
        case "transit":
            mkTransport = .transit
        default:
            mkTransport = .automobile
        }

        let routes = try await calculateRoute(
            from: origin.coordinate,
            to: destination.coordinate,
            transportType: mkTransport,
            useCase: useCase
        )
        let serializedRoutes: [[String: Any]] = routes.map { route in
            [
                "name": route.name,
                "distance_meters": route.distanceMeters,
                "expected_travel_time_seconds": route.expectedTravelTimeSeconds,
                "provider": route.provider,
                "use_case": route.useCase,
            ]
        }
        let primary = routes.first
        return [
            "ok": true,
            "provider": Self.provider,
            "provider_label": "Apple 地图",
            "origin": [
                "name": origin.name,
                "lat": origin.coordinate.latitude,
                "lng": origin.coordinate.longitude,
            ],
            "destination": [
                "name": destination.name,
                "lat": destination.coordinate.latitude,
                "lng": destination.coordinate.longitude,
            ],
            "distance_meters": primary?.distanceMeters ?? 0,
            "expected_travel_time_seconds": primary?.expectedTravelTimeSeconds ?? 0,
            "routes": serializedRoutes,
        ]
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

    public func evaluatePolicy(reason: String) async throws -> Bool {
        try await authenticateForMGRSApproval(reason: reason)
    }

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

    public func storeSecret(_ secret: String, account: String, requireBiometrics: Bool = false) throws {
        guard !account.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw AppleEcosystemError.invalidInput("Valid account required")
        }
        let query = itemQuery(account: account)
        var attributes: [String: Any] = [kSecValueData as String: Data(secret.utf8)]
        if requireBiometrics {
            var error: Unmanaged<CFError>?
            guard let access = SecAccessControlCreateWithFlags(
                nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, .biometryCurrentSet, &error
            ) else {
                let detail = error?.takeRetainedValue().localizedDescription ?? "Access control unavailable"
                throw AppleEcosystemError.executionFailed(detail)
            }
            attributes[kSecAttrAccessControl as String] = access
        }

        var item = query.merging(attributes) { _, new in new }
        if !requireBiometrics {
            item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        }
        let addStatus = SecItemAdd(item as CFDictionary, nil)
        let status = addStatus == errSecDuplicateItem
            ? SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
            : addStatus
        guard status == errSecSuccess else {
            throw AppleEcosystemError.executionFailed("Keychain store failed with OSStatus \(status)")
        }
    }

    public func loadSecret(account: String) -> String? {
        try? readSecret(account: account)
    }

    func readSecret(account: String) throws -> String? {
        var query = itemQuery(account: account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data,
              let value = String(data: data, encoding: .utf8) else {
            throw AppleEcosystemError.executionFailed("Keychain read failed with OSStatus \(status)")
        }
        return value
    }

    public func deleteSecret(account: String) {
        SecItemDelete(itemQuery(account: account) as CFDictionary)
    }

    private func itemQuery(account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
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

@available(iOS 16.0, *)
public struct MimiAppShortcuts: AppShortcutsProvider {
    public static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: MimiRunTaskIntent(),
            phrases: [
                "Ask \(.applicationName)",
                "Run a task in \(.applicationName)",
            ],
            shortTitle: "Ask Mimi",
            systemImageName: "sparkles"
        )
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

    public weak var webView: WKWebView?
    public var originAuthorizer: ((WKFrameInfo) -> Bool)?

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

    private static func doubleValue(_ raw: Any?) -> Double? {
        if let d = raw as? Double, d.isFinite { return d }
        if let n = raw as? NSNumber {
            let d = n.doubleValue
            return d.isFinite ? d : nil
        }
        if let s = raw as? String, let d = Double(s.trimmingCharacters(in: .whitespacesAndNewlines)), d.isFinite {
            return d
        }
        return nil
    }

    private static func intValue(_ raw: Any?) -> Int? {
        if let i = raw as? Int { return i }
        if let n = raw as? NSNumber { return n.intValue }
        if let s = raw as? String, let i = Int(s.trimmingCharacters(in: .whitespacesAndNewlines)) {
            return i
        }
        return nil
    }

    private static func boolValue(_ raw: Any?) -> Bool? {
        if let b = raw as? Bool { return b }
        if let n = raw as? NSNumber { return n.boolValue }
        if let s = raw as? String {
            switch s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
            case "true", "1", "yes": return true
            case "false", "0", "no": return false
            default: return nil
            }
        }
        return nil
    }

    private static func jsStringLiteral(_ value: String) -> String {
        if let data = try? JSONSerialization.data(withJSONObject: [value], options: []),
           let raw = String(data: data, encoding: .utf8),
           raw.count >= 2 {
            return String(raw.dropFirst().dropLast())
        }
        return "\"\""
    }

    @MainActor
    private func deliverCallback(
        requestId: String,
        payload: [String: Any],
        alsoResolveAppleMaps: Bool = false
    ) {
        let payloadJSON: String
        if JSONSerialization.isValidJSONObject(payload),
           let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
           let encoded = String(data: data, encoding: .utf8) {
            payloadJSON = encoded
        } else {
            payloadJSON = "{\"ok\":false,\"provider\":\"apple_maps\",\"error\":\"json_serialization_failed\"}"
        }
        let idLiteral = Self.jsStringLiteral(requestId)
        var script = "window.__mimiAppleEcosystemCallback?.(\(idLiteral), \(payloadJSON));"
        if alsoResolveAppleMaps {
            script = "window.__mimiAppleMapsResolve?.(\(idLiteral), \(payloadJSON));\n" + script
        }
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    public func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard message.name == Self.messageHandlerName,
              message.frameInfo.isMainFrame,
              (originAuthorizer?(message.frameInfo) ?? true),
              let body = message.body as? [String: Any],
              let op = body["op"] as? String else {
            return
        }

        let requestId = (body["requestId"] as? String) ?? (body["id"] as? String) ?? ""

        switch op {
        case "capabilities":
            let payload: [String: Any] = [
                "ok": true,
                "native_map_provider": AppleMapKitNativeHook.provider,
                "capabilities": capabilityMatrixSnapshot(),
            ]
            Task { @MainActor [weak self] in
                self?.deliverCallback(requestId: requestId, payload: payload)
            }

        case "setConsent":
            guard let rawCap = body["capability"] as? String,
                  let cap = AppleEcosystemCapability(rawValue: rawCap),
                  let granted = Self.boolValue(body["granted"]) else {
                Task { @MainActor [weak self] in
                    self?.deliverCallback(
                        requestId: requestId,
                        payload: ["ok": false, "error": "Invalid capability or granted flag"]
                    )
                }
                return
            }
            consentGuard.setConsent(granted, for: cap)
            let payload: [String: Any] = [
                "ok": true,
                "capability": cap.rawValue,
                "granted": granted,
                "native_map_provider": AppleMapKitNativeHook.provider,
                "capabilities": capabilityMatrixSnapshot(),
            ]
            Task { @MainActor [weak self] in
                self?.deliverCallback(requestId: requestId, payload: payload)
            }

        case "maps_search":
            let query = (body["query"] as? String) ?? ""
            let lat = Self.doubleValue(body["lat"])
            let lng = Self.doubleValue(body["lng"])
            let center: CLLocationCoordinate2D? = {
                if let lat = lat, let lng = lng {
                    let coord = CLLocationCoordinate2D(latitude: lat, longitude: lng)
                    return CLLocationCoordinate2DIsValid(coord) ? coord : nil
                }
                return nil
            }()
            let useCase = (body["useCase"] as? String) ?? (body["use_case"] as? String) ?? "general"
            Task { [weak self] in
                guard let self = self else { return }
                do {
                    let results = try await self.mapKit.searchPlaces(
                        query: query,
                        regionCenter: center,
                        useCase: useCase
                    )
                    let mapped: [[String: Any]] = results.map { item in
                        let coord = CLLocationCoordinate2D(latitude: item.latitude, longitude: item.longitude)
                        return [
                            "name": item.name,
                            "address": item.address,
                            "lat": item.latitude,
                            "lng": item.longitude,
                            "latitude": item.latitude,
                            "longitude": item.longitude,
                            "provider": item.provider,
                            "use_case": item.useCase,
                            "map_url": AppleMapKitNativeHook.canonicalAppleMapsURL(coordinate: coord, name: item.name),
                        ]
                    }
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": true,
                                "provider": AppleMapKitNativeHook.provider,
                                "provider_label": "Apple 地图",
                                "query": query,
                                "results": mapped,
                            ],
                            alsoResolveAppleMaps: true
                        )
                    }
                } catch {
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": false,
                                "provider": AppleMapKitNativeHook.provider,
                                "error": error.localizedDescription,
                            ],
                            alsoResolveAppleMaps: true
                        )
                    }
                }
            }

        case "maps_snapshot":
            let query = body["query"] as? String
            let lat = Self.doubleValue(body["lat"])
            let lng = Self.doubleValue(body["lng"])
            let spanMeters = Self.doubleValue(body["spanMeters"] ?? body["span_meters"]) ?? 1400
            let width = Self.intValue(body["width"]) ?? 640
            let height = Self.intValue(body["height"]) ?? 360
            let mapType = (body["mapType"] as? String) ?? (body["map_type"] as? String) ?? "standard"
            let darkMode = Self.boolValue(body["darkMode"] ?? body["dark_mode"]) ?? false
            Task { [weak self] in
                guard let self = self else { return }
                do {
                    let payload = try await self.mapKit.resolveAndSnapshot(
                        query: query,
                        lat: lat,
                        lng: lng,
                        spanMeters: spanMeters,
                        width: width,
                        height: height,
                        mapType: mapType,
                        darkMode: darkMode
                    )
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: payload,
                            alsoResolveAppleMaps: true
                        )
                    }
                } catch {
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": false,
                                "provider": AppleMapKitNativeHook.provider,
                                "error": error.localizedDescription,
                            ],
                            alsoResolveAppleMaps: true
                        )
                    }
                }
            }

        case "maps_route":
            let originQuery = (body["origin"] as? String) ?? (body["originQuery"] as? String) ?? (body["from"] as? String)
            let originLat = Self.doubleValue(body["originLat"] ?? body["origin_lat"])
            let originLng = Self.doubleValue(body["originLng"] ?? body["origin_lng"])
            let destinationQuery = (body["destination"] as? String) ?? (body["destinationQuery"] as? String) ?? (body["to"] as? String)
            let destLat = Self.doubleValue(body["destLat"] ?? body["dest_lat"])
            let destLng = Self.doubleValue(body["destLng"] ?? body["dest_lng"])
            let transportType = (body["transportType"] as? String) ?? (body["transport_type"] as? String) ?? "automobile"
            let useCase = (body["useCase"] as? String) ?? (body["use_case"] as? String) ?? "general"
            Task { [weak self] in
                guard let self = self else { return }
                do {
                    let payload = try await self.mapKit.estimateRoute(
                        originQuery: originQuery,
                        originLat: originLat,
                        originLng: originLng,
                        destinationQuery: destinationQuery,
                        destLat: destLat,
                        destLng: destLng,
                        transportType: transportType,
                        useCase: useCase
                    )
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: payload,
                            alsoResolveAppleMaps: true
                        )
                    }
                } catch {
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": false,
                                "provider": AppleMapKitNativeHook.provider,
                                "error": error.localizedDescription,
                            ],
                            alsoResolveAppleMaps: true
                        )
                    }
                }
            }

        case "local_auth":
            let reason = (body["reason"] as? String) ?? "Confirm sensitive Mimi action"
            Task { [weak self] in
                guard let self = self else { return }
                do {
                    let authenticated = try await self.localAuth.evaluatePolicy(reason: reason)
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": true,
                                "authenticated": authenticated,
                            ]
                        )
                    }
                } catch {
                    await MainActor.run {
                        self.deliverCallback(
                            requestId: requestId,
                            payload: [
                                "ok": false,
                                "authenticated": false,
                                "error": error.localizedDescription,
                            ]
                        )
                    }
                }
            }

        default:
            if !requestId.isEmpty {
                Task { @MainActor [weak self] in
                    self?.deliverCallback(
                        requestId: requestId,
                        payload: [
                            "ok": false,
                            "error": "unsupported_op",
                            "op": op,
                        ]
                    )
                }
            }
        }
    }
}
