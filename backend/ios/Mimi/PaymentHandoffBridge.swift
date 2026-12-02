import Combine
import Foundation
#if canImport(UIKit)
import UIKit
#endif

/// PAY03: Native iOS Payment & Authentication Handoff Bridge.
///
/// Security Invariants:
/// - Validates merchant origin before opening external payment/auth apps or Universal Links.
/// - Binds `handoffId`, `orderId`, single-use `nonce`, `authContextHash`, and `pairedDeviceId`.
/// - Requires explicit host user approval (`userApproved == true`) before launch.
/// - CRITICAL: Universal Link (`NSUserActivity`) or custom-scheme (`mimi://`) return callbacks
///   NEVER mark an order paid. Return parsing transitions strictly to
///   `RETURNED_PENDING_MERCHANT_READBACK` and requires authoritative merchant order readback.
/// - Provides automatic fallback metadata (`FALLBACK_MANUAL_TAKEOVER`) preserving
///   `fallbackCashierURL` and `rawMerchantQRPayload` when target app launch fails.
public enum HandoffKind: String, Codable, Sendable {
    case payment
    case auth
}

public enum HandoffChannel: String, Codable, Sendable {
    case wechatPay = "wechat_pay"
    case alipay
    case applePay = "apple_pay"
    case googlePay = "google_pay"
    case savedMerchantCard = "saved_merchant_card"
    case rawMerchantQR = "raw_merchant_qr"
}

public enum HandoffAuthType: String, Codable, Sendable {
    case oauthLogin = "oauth_login"
    case smsOTP = "sms_otp"
    case bankAuth = "bank_auth"
    case passkey
}

public enum HandoffState: String, Codable, Sendable {
    case created = "CREATED"
    case awaitingUserApproval = "AWAITING_USER_APPROVAL"
    case dispatchedToDevice = "DISPATCHED_TO_DEVICE"
    case localCashierOrQR = "LOCAL_CASHIER_OR_QR"
    case deviceLaunched = "DEVICE_LAUNCHED"
    case returnedPendingMerchantReadback = "RETURNED_PENDING_MERCHANT_READBACK"
    case confirmedPaid = "CONFIRMED_PAID"
    case merchantFailed = "MERCHANT_FAILED"
    case reconciliationUnknown = "RECONCILIATION_UNKNOWN"
    case fallbackManualTakeover = "FALLBACK_MANUAL_TAKEOVER"
    case cancelled = "CANCELLED"
}

public struct PaymentHandoffDispatchRequest: Codable, Sendable, Equatable {
    public let handoffId: String
    public let orderId: String
    public let nonce: String
    public let authContextHash: String
    public let pairedDeviceId: String
    public let merchantOrigin: String
    public let targetURL: URL
    public let universalLinkURL: URL?
    public let fallbackCashierURL: URL
    public let rawMerchantQRPayload: String?
    public let handoffKind: HandoffKind
    public let channel: HandoffChannel?
    public let authType: HandoffAuthType?
    public let userApproved: Bool

    public init(
        handoffId: String,
        orderId: String,
        nonce: String,
        authContextHash: String,
        pairedDeviceId: String,
        merchantOrigin: String,
        targetURL: URL,
        universalLinkURL: URL? = nil,
        fallbackCashierURL: URL,
        rawMerchantQRPayload: String? = nil,
        handoffKind: HandoffKind,
        channel: HandoffChannel? = nil,
        authType: HandoffAuthType? = nil,
        userApproved: Bool
    ) {
        self.handoffId = handoffId
        self.orderId = orderId
        self.nonce = nonce
        self.authContextHash = authContextHash
        self.pairedDeviceId = pairedDeviceId
        self.merchantOrigin = merchantOrigin
        self.targetURL = targetURL
        self.universalLinkURL = universalLinkURL
        self.fallbackCashierURL = fallbackCashierURL
        self.rawMerchantQRPayload = rawMerchantQRPayload
        self.handoffKind = handoffKind
        self.channel = channel
        self.authType = authType
        self.userApproved = userApproved
    }

    enum CodingKeys: String, CodingKey {
        case handoffId = "handoff_id"
        case orderId = "order_id"
        case nonce
        case authContextHash = "auth_context_hash"
        case pairedDeviceId = "paired_device_id"
        case merchantOrigin = "merchant_origin"
        case targetURL = "target_url"
        case universalLinkURL = "universal_link_url"
        case fallbackCashierURL = "fallback_cashier_url"
        case rawMerchantQRPayload = "raw_merchant_qr_payload"
        case handoffKind = "handoff_kind"
        case channel
        case authType = "auth_type"
        case userApproved = "user_approved"
    }
}

public struct PaymentHandoffLaunchOutcome: Sendable, Equatable {
    public let launched: Bool
    public let state: HandoffState
    public let reasonCode: String
    public let fallbackCashierURL: URL
    public let rawMerchantQRPayload: String?
}

public struct PaymentHandoffReturnEvent: Sendable, Equatable {
    public let handoffId: String
    public let orderId: String
    public let nonce: String
    public let authContextHash: String
    public let pairedDeviceId: String
    public let state: HandoffState
    public let requiresMerchantReadback: Bool
    public let canClaimPaid: Bool
    public let callbackPaidClaimIgnored: Bool
    public let sourceURL: URL
}

public enum PaymentHandoffBridgeError: Error, Equatable {
    case userApprovalRequired
    case untrustedMerchantOrigin
    case invalidReturnURL
    case bindingMismatch(String)
    case nonceReplayDetected
    case hostRequestFailed(Int)
}

public enum HandoffOriginValidator {
    public static func normalizedOrigin(from url: URL) -> String? {
        guard let scheme = url.scheme?.lowercased(),
              scheme == "https" || scheme == "http",
              let host = url.host?.lowercased(), !host.isEmpty,
              url.user == nil,
              url.password == nil else {
            return nil
        }
        if scheme == "http", host != "127.0.0.1", host != "localhost", host != "::1" {
            return nil
        }
        let defaultPort = (scheme == "https") ? 443 : 80
        if let port = url.port, port != defaultPort {
            return "\(scheme)://\(host):\(port)"
        }
        return "\(scheme)://\(host)"
    }

    public static func isAuthorized(_ url: URL, expectedOrigin: String) -> Bool {
        guard let expectedURL = URL(string: expectedOrigin),
              let expectedNorm = normalizedOrigin(from: expectedURL),
              let actualNorm = normalizedOrigin(from: url) else {
            return false
        }
        return actualNorm == expectedNorm
    }
}

@MainActor
public final class PaymentHandoffBridge: ObservableObject {
    @Published public private(set) var lastState: HandoffState = .created
    @Published public private(set) var lastReturnEvent: PaymentHandoffReturnEvent?

    private let expectedReturnBaseURL: URL?
    private let returnScheme: String
    private let urlSession: URLSession
    private var spentNonces: Set<String> = []

    public init(
        expectedReturnBaseURL: URL? = nil,
        returnScheme: String = "mimi",
        urlSession: URLSession = .shared
    ) {
        self.expectedReturnBaseURL = expectedReturnBaseURL
        self.returnScheme = returnScheme.lowercased()
        self.urlSession = urlSession
    }

    /// Launch external app / Universal Link after validating MGRS user approval and merchant origin.
    public func launchHandoff(
        _ request: PaymentHandoffDispatchRequest,
        universalLinksOnly: Bool = true
    ) async throws -> PaymentHandoffLaunchOutcome {
        guard request.userApproved else {
            throw PaymentHandoffBridgeError.userApprovalRequired
        }
        guard HandoffOriginValidator.isAuthorized(request.targetURL, expectedOrigin: request.merchantOrigin),
              HandoffOriginValidator.isAuthorized(request.fallbackCashierURL, expectedOrigin: request.merchantOrigin) else {
            throw PaymentHandoffBridgeError.untrustedMerchantOrigin
        }

        let launchURL: URL
        if let universal = request.universalLinkURL {
            guard HandoffOriginValidator.isAuthorized(universal, expectedOrigin: request.merchantOrigin) else {
                throw PaymentHandoffBridgeError.untrustedMerchantOrigin
            }
            launchURL = universal
        } else {
            launchURL = request.targetURL
        }

        #if canImport(UIKit)
        let options: [UIApplication.OpenExternalURLOptionsKey: Any] = universalLinksOnly
            ? [.universalLinksOnly: true]
            : [:]
        let opened = await withCheckedContinuation { continuation in
            UIApplication.shared.open(launchURL, options: options) { success in
                continuation.resume(returning: success)
            }
        }
        if opened {
            lastState = .deviceLaunched
            return PaymentHandoffLaunchOutcome(
                launched: true,
                state: .deviceLaunched,
                reasonCode: "DEVICE_LAUNCHED",
                fallbackCashierURL: request.fallbackCashierURL,
                rawMerchantQRPayload: request.rawMerchantQRPayload
            )
        }
        #endif

        // Automatic fallback preserving cashier URL and raw merchant QR payload
        lastState = .fallbackManualTakeover
        return PaymentHandoffLaunchOutcome(
            launched: false,
            state: .fallbackManualTakeover,
            reasonCode: "APP_UNREACHABLE_OR_NOT_INSTALLED",
            fallbackCashierURL: request.fallbackCashierURL,
            rawMerchantQRPayload: request.rawMerchantQRPayload
        )
    }

    /// Parse NSUserActivity Universal Link return without EVER marking the order paid.
    public func handleUniversalLinkActivity(
        _ userActivity: NSUserActivity,
        pendingRequest: PaymentHandoffDispatchRequest
    ) throws -> PaymentHandoffReturnEvent {
        guard userActivity.activityType == NSUserActivityTypeBrowsingWeb,
              let url = userActivity.webpageURL else {
            throw PaymentHandoffBridgeError.invalidReturnURL
        }
        return try handleReturnURL(url, pendingRequest: pendingRequest)
    }

    /// Parse Universal Link or `mimi://` return callback strictly into `RETURNED_PENDING_MERCHANT_READBACK`.
    public func handleReturnURL(
        _ url: URL,
        pendingRequest: PaymentHandoffDispatchRequest
    ) throws -> PaymentHandoffReturnEvent {
        let scheme = url.scheme?.lowercased() ?? ""
        if scheme == "https" || scheme == "http" {
            let allowedOrigin = expectedReturnBaseURL.flatMap { HandoffOriginValidator.normalizedOrigin(from: $0) }
                ?? pendingRequest.merchantOrigin
            guard HandoffOriginValidator.isAuthorized(url, expectedOrigin: allowedOrigin) else {
                throw PaymentHandoffBridgeError.untrustedMerchantOrigin
            }
        } else if scheme != returnScheme {
            throw PaymentHandoffBridgeError.invalidReturnURL
        }

        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            throw PaymentHandoffBridgeError.invalidReturnURL
        }
        let queryMap = Dictionary(
            (components.queryItems ?? []).compactMap { item -> (String, String)? in
                guard let value = item.value else { return nil }
                return (item.name, value)
            },
            uniquingKeysWith: { _, latest in latest }
        )

        guard queryMap["handoff_id"] == pendingRequest.handoffId else {
            throw PaymentHandoffBridgeError.bindingMismatch("handoff_id")
        }
        guard queryMap["order_id"] == pendingRequest.orderId else {
            throw PaymentHandoffBridgeError.bindingMismatch("order_id")
        }
        guard queryMap["auth_context_hash"] == pendingRequest.authContextHash else {
            throw PaymentHandoffBridgeError.bindingMismatch("auth_context_hash")
        }
        guard queryMap["paired_device_id"] == pendingRequest.pairedDeviceId else {
            throw PaymentHandoffBridgeError.bindingMismatch("paired_device_id")
        }
        guard let nonce = queryMap["nonce"], !nonce.isEmpty, nonce == pendingRequest.nonce else {
            throw PaymentHandoffBridgeError.bindingMismatch("nonce")
        }
        guard !spentNonces.contains(nonce) else {
            throw PaymentHandoffBridgeError.nonceReplayDetected
        }
        spentNonces.insert(nonce)

        let hadPaidClaim = (queryMap["paid"] != nil || queryMap["status"] != nil || queryMap["claimed_status"] != nil)
        // CRITICAL: Universal Link / App return NEVER directly marks an order paid.
        let event = PaymentHandoffReturnEvent(
            handoffId: pendingRequest.handoffId,
            orderId: pendingRequest.orderId,
            nonce: nonce,
            authContextHash: pendingRequest.authContextHash,
            pairedDeviceId: pendingRequest.pairedDeviceId,
            state: .returnedPendingMerchantReadback,
            requiresMerchantReadback: true,
            canClaimPaid: false,
            callbackPaidClaimIgnored: hadPaidClaim,
            sourceURL: url
        )
        lastState = .returnedPendingMerchantReadback
        lastReturnEvent = event
        return event
    }

    /// Forward verified app-return metadata to host `/api/features/payment_handoff/callback`.
    public func submitReturnToHost(
        baseURL: URL,
        sessionToken: String,
        event: PaymentHandoffReturnEvent
    ) async throws -> Data {
        guard let endpoint = URL(string: "/api/features/payment_handoff/callback", relativeTo: baseURL) else {
            throw PaymentHandoffBridgeError.invalidReturnURL
        }
        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(sessionToken)", forHTTPHeaderField: "Authorization")

        let payload: [String: Any] = [
            "handoff_id": event.handoffId,
            "order_id": event.orderId,
            "nonce": event.nonce,
            "auth_context_hash": event.authContextHash,
            "paired_device_id": event.pairedDeviceId,
            "callback_url": event.sourceURL.absoluteString,
        ]
        request.httpBody = try JSONSerialization.data(withJSONObject: payload, options: [])

        let (data, response) = try await urlSession.data(for: request)
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw PaymentHandoffBridgeError.hostRequestFailed(http.statusCode)
        }
        return data
    }
}
