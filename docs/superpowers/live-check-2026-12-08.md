# Live check: read-only production access

## 1. Connection

- current_user: ops_readonly
- transaction_read_only: on
- statement_timeout: 8s
- USAGE on schema public: yes
- USAGE on schema payments: yes
- USAGE on schema ops: yes

## 2. Empty excluded list

- empty excluded list keeps rows: true

## 3. Tables

SELECT is on the table or on any column. Not granted: expected columns that exist but this login can't read.

| table | exists | SELECT | missing columns | not granted | est. rows | createdAt index |
|---|---|---|---|---|---|---|
| public."User" | yes | yes | none | none | 40590 | yes |
| public."UserIdentity" | yes | yes | none | none | 7364 | no |
| public."ChatSession" | yes | yes | none | none | 12263 | yes |
| public."Message" | yes | yes | none | none | 105490 | yes |
| public."ChatSessionMember" | yes | yes | none | none | 12251 | no |
| public."ChatMembershipPeriod" | yes | yes | none | none | 12403 | no |
| public."ChatInvite" | yes | yes | none | none | 127 | no |
| public."ChatInviteRedemption" | yes | yes | none | none | never analyzed | no |
| public."FlightSearchRequest" | yes | yes | none | none | 21385 | no |
| public."FlightSearchResult" | yes | yes | none | none | 19658 | no |
| public."FlightOption" | yes | yes | searchRequestId | none | 1911514 | no |
| public."HotelSearchRequest" | yes | yes | none | none | 810 | no |
| public."HotelSearchResult" | yes | yes | none | none | 811 | no |
| public."FlightBooking" | yes | yes | none | none | 1081 | yes |
| public."HotelBookingState" | yes | yes | none | none | 19 | yes |
| payments."PaymentOrder" | yes | yes | none | none | 1037 | no |
| payments."PaymentTransaction" | yes | yes | none | none | 567 | yes |
| payments."Refund" | yes | yes | none | none | never analyzed | no |
| public."Wallet" | yes | yes | none | none | 6246 | no |
| public."WalletEntry" | yes | yes | none | none | 6893 | yes |
| public."SupportTicket" | yes | yes | none | none | 55 | no |
| public."Referral" | yes | yes | none | none | 41 | yes |
| public."AnalyticsEvent" | yes | yes | none | none | 651990 | no |
| public."SourceVisit" | yes | yes | none | none | 54364 | yes |
| public."AssistantMessageFeedback" | yes | yes | none | none | 107 | no |
| public."LlmCallLog" | yes | yes | none | none | 120200 | yes |
| public."UnifiedChatFlowState" | yes | yes | none | none | 12066 | no |
| public."HotelCatalogueSyncRun" | yes | yes | none | none | 25 | no |

Near or over 1M rows without a `createdAt` index: none

### Columns and indexes

#### public."User"

Columns: id text, email text, passwordHash text, name text, phone text, dateOfBirth text, nationality text, lastLoginAt timestamp(3) without time zone, defaultUserPreference jsonb, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, deletedAt timestamp(3) without time zone, hasCompletedWelcomeTour boolean, groupAvatar text, privacyAcceptedAt timestamp(3) without time zone, signupSource text, seenTips text[], phoneHash text, guestSecretHash text, referralCode text

- `CREATE INDEX "User_createdAt_idx" ON public."User" USING btree ("createdAt")`
- `CREATE INDEX "User_email_idx" ON public."User" USING btree (email)`
- `CREATE UNIQUE INDEX "User_email_key" ON public."User" USING btree (email)`
- `CREATE INDEX "User_phoneHash_idx" ON public."User" USING btree ("phoneHash")`
- `CREATE UNIQUE INDEX "User_pkey" ON public."User" USING btree (id)`
- `CREATE UNIQUE INDEX "User_referralCode_key" ON public."User" USING btree ("referralCode")`
- `CREATE INDEX "User_signupSource_createdAt_idx" ON public."User" USING btree ("signupSource", "createdAt")`

#### public."UserIdentity"

Columns: id text, userId text, provider "AuthProvider", providerUserId text, email text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "UserIdentity_email_idx" ON public."UserIdentity" USING btree (email)`
- `CREATE UNIQUE INDEX "UserIdentity_pkey" ON public."UserIdentity" USING btree (id)`
- `CREATE UNIQUE INDEX "UserIdentity_provider_providerUserId_key" ON public."UserIdentity" USING btree (provider, "providerUserId")`
- `CREATE INDEX "UserIdentity_userId_idx" ON public."UserIdentity" USING btree ("userId")`

#### public."ChatSession"

Columns: id text, userId text, title text, isActive boolean, latestExtractedIntentId text, lastMessageId text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, chatType text, panelCards jsonb, latitude double precision, longitude double precision, preferredCurrency text, hotelShortlist jsonb, creationRequestId text, isGroupChat boolean, description text, groupPhoto text, groupInfoVersion integer, preferenceVersion integer, preferenceEditorUserId text, preferenceEditorName text, preferenceEditorExpiresAt timestamp(3) without time zone

- `CREATE INDEX "ChatSession_createdAt_idx" ON public."ChatSession" USING btree ("createdAt")`
- `CREATE UNIQUE INDEX "ChatSession_creationRequestId_key" ON public."ChatSession" USING btree ("creationRequestId")`
- `CREATE UNIQUE INDEX "ChatSession_pkey" ON public."ChatSession" USING btree (id)`
- `CREATE INDEX "ChatSession_userId_idx" ON public."ChatSession" USING btree ("userId")`

#### public."Message"

Columns: id text, chatSessionId text, userId text, role "MessageRole", content text, metadata jsonb, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, kind text, clientMessageId text, deletedAt timestamp(3) without time zone

- `CREATE INDEX "Message_chatSessionId_idx" ON public."Message" USING btree ("chatSessionId")`
- `CREATE UNIQUE INDEX "Message_chatSessionId_userId_clientMessageId_key" ON public."Message" USING btree ("chatSessionId", "userId", "clientMessageId")`
- `CREATE INDEX "Message_createdAt_idx" ON public."Message" USING btree ("createdAt")`
- `CREATE UNIQUE INDEX "Message_pkey" ON public."Message" USING btree (id)`
- `CREATE INDEX "Message_userId_idx" ON public."Message" USING btree ("userId")`

#### public."ChatSessionMember"

Columns: id text, chatSessionId text, userId text, role "ChatMemberRole", nickname text, joinedAt timestamp(3) without time zone, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, lastReadAt timestamp(3) without time zone, status "ChatMembershipStatus", endedAt timestamp(3) without time zone, endedByUserId text, coHostSince timestamp(3) without time zone, visibilityGeneration integer

- `CREATE INDEX "ChatSessionMember_chatSessionId_idx" ON public."ChatSessionMember" USING btree ("chatSessionId")`
- `CREATE UNIQUE INDEX "ChatSessionMember_chatSessionId_userId_key" ON public."ChatSessionMember" USING btree ("chatSessionId", "userId")`
- `CREATE UNIQUE INDEX "ChatSessionMember_one_active_owner_per_chat" ON public."ChatSessionMember" USING btree ("chatSessionId") WHERE ((role = 'OWNER'::"ChatMemberRole") AND (status = 'ACTIVE'::"ChatMembershipStatus"))`
- `CREATE UNIQUE INDEX "ChatSessionMember_pkey" ON public."ChatSessionMember" USING btree (id)`
- `CREATE INDEX "ChatSessionMember_userId_idx" ON public."ChatSessionMember" USING btree ("userId")`

#### public."ChatMembershipPeriod"

Columns: id text, membershipId text, visibleFrom timestamp(3) without time zone, endedAt timestamp(3) without time zone, createdAt timestamp(3) without time zone, generation integer

- `CREATE INDEX "ChatMembershipPeriod_membershipId_visibleFrom_idx" ON public."ChatMembershipPeriod" USING btree ("membershipId", "visibleFrom")`
- `CREATE UNIQUE INDEX "ChatMembershipPeriod_pkey" ON public."ChatMembershipPeriod" USING btree (id)`

#### public."ChatInvite"

Columns: id text, chatSessionId text, token text, createdBy text, expiresAt timestamp(3) without time zone, revokedAt timestamp(3) without time zone, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, historyAccess "ChatInviteHistoryAccess", channel "ChatInviteChannel", recipientEmail text, clientActionId text, emailSentAt timestamp(3) without time zone, emailMessageId text, emailDeliveryError text

- `CREATE UNIQUE INDEX "ChatInvite_chatSessionId_createdBy_clientActionId_key" ON public."ChatInvite" USING btree ("chatSessionId", "createdBy", "clientActionId")`
- `CREATE INDEX "ChatInvite_chatSessionId_idx" ON public."ChatInvite" USING btree ("chatSessionId")`
- `CREATE UNIQUE INDEX "ChatInvite_pkey" ON public."ChatInvite" USING btree (id)`
- `CREATE INDEX "ChatInvite_token_idx" ON public."ChatInvite" USING btree (token)`
- `CREATE UNIQUE INDEX "ChatInvite_token_key" ON public."ChatInvite" USING btree (token)`

#### public."ChatInviteRedemption"

Columns: id text, inviteId text, membershipId text, userId text, redeemedAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "ChatInviteRedemption_inviteId_userId_key" ON public."ChatInviteRedemption" USING btree ("inviteId", "userId")`
- `CREATE INDEX "ChatInviteRedemption_membershipId_redeemedAt_idx" ON public."ChatInviteRedemption" USING btree ("membershipId", "redeemedAt")`
- `CREATE UNIQUE INDEX "ChatInviteRedemption_pkey" ON public."ChatInviteRedemption" USING btree (id)`

#### public."FlightSearchRequest"

Columns: id text, chatSessionId text, userId text, originCode text, destinationCode text, departureDate timestamp(3) without time zone, returnDate timestamp(3) without time zone, adults integer, children integer, infants integer, cabinClass "CabinClass", currencyCode text, searchHash text, isRoundTrip boolean, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "FlightSearchRequest_chatSessionId_idx" ON public."FlightSearchRequest" USING btree ("chatSessionId")`
- `CREATE INDEX "FlightSearchRequest_departureDate_idx" ON public."FlightSearchRequest" USING btree ("departureDate")`
- `CREATE UNIQUE INDEX "FlightSearchRequest_pkey" ON public."FlightSearchRequest" USING btree (id)`
- `CREATE INDEX "FlightSearchRequest_searchHash_idx" ON public."FlightSearchRequest" USING btree ("searchHash")`
- `CREATE INDEX "FlightSearchRequest_userId_idx" ON public."FlightSearchRequest" USING btree ("userId")`

#### public."FlightSearchResult"

Columns: id text, searchRequestId text, resultGroup integer, relevanceScore double precision, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "FlightSearchResult_pkey" ON public."FlightSearchResult" USING btree (id)`
- `CREATE INDEX "FlightSearchResult_searchRequestId_idx" ON public."FlightSearchResult" USING btree ("searchRequestId")`

#### public."FlightOption"

Columns: id text, searchResultId text, airline text, flightNumber text, departureTime timestamp(3) without time zone, arrivalTime timestamp(3) without time zone, duration integer, stops integer, basePrice double precision, totalPrice double precision, currency text, availableSeats integer, cabinClass "CabinClass", details jsonb, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, departureTimeRaw text, arrivalTimeRaw text

- `CREATE INDEX "FlightOption_airline_idx" ON public."FlightOption" USING btree (airline)`
- `CREATE INDEX "FlightOption_departureTime_idx" ON public."FlightOption" USING btree ("departureTime")`
- `CREATE UNIQUE INDEX "FlightOption_pkey" ON public."FlightOption" USING btree (id)`
- `CREATE INDEX "FlightOption_searchResultId_idx" ON public."FlightOption" USING btree ("searchResultId")`

#### public."HotelSearchRequest"

Columns: id text, chatSessionId text, userId text, destinationName text, destinationLat double precision, destinationLng double precision, checkInDate timestamp(3) without time zone, checkOutDate timestamp(3) without time zone, adults integer, children integer, currency text, filters jsonb, searchHash text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "HotelSearchRequest_chatSessionId_idx" ON public."HotelSearchRequest" USING btree ("chatSessionId")`
- `CREATE INDEX "HotelSearchRequest_checkInDate_idx" ON public."HotelSearchRequest" USING btree ("checkInDate")`
- `CREATE UNIQUE INDEX "HotelSearchRequest_pkey" ON public."HotelSearchRequest" USING btree (id)`
- `CREATE INDEX "HotelSearchRequest_searchHash_idx" ON public."HotelSearchRequest" USING btree ("searchHash")`
- `CREATE INDEX "HotelSearchRequest_userId_idx" ON public."HotelSearchRequest" USING btree ("userId")`

#### public."HotelSearchResult"

Columns: id text, searchRequestId text, provider text, rawResponse jsonb, retainedUntil timestamp(3) without time zone, createdAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "HotelSearchResult_pkey" ON public."HotelSearchResult" USING btree (id)`
- `CREATE INDEX "HotelSearchResult_retainedUntil_idx" ON public."HotelSearchResult" USING btree ("retainedUntil")`
- `CREATE INDEX "HotelSearchResult_searchRequestId_idx" ON public."HotelSearchResult" USING btree ("searchRequestId")`

#### public."FlightBooking"

Columns: id text, userId text, provider text, providerBookingId text, pnr text, ticketNumbers text[], idempotencyKey text, searchRequestId text, fareOptionId text, fareSnapshotJson jsonb, conditionsJson jsonb, amountPayable numeric(12,2), currency text, status "FlightBookingStatus", failureReason text, contactEmail text, contactPhone text, gstInfoJson jsonb, bookRequestJson jsonb, bookResponseJson jsonb, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, ticketedAt timestamp(3) without time zone, cancelledAt timestamp(3) without time zone, paymentOrderId text, paymentStatus text, paymentTransactionId text, confirmationEmailSentAt timestamp(3) without time zone, chatSessionId text, visibleToUserIds text[], walletAmount integer, details jsonb, pricingRules jsonb

- `CREATE INDEX "FlightBooking_chatSessionId_idx" ON public."FlightBooking" USING btree ("chatSessionId")`
- `CREATE INDEX "FlightBooking_paymentOrderId_idx" ON public."FlightBooking" USING btree ("paymentOrderId")`
- `CREATE INDEX "FlightBooking_paymentStatus_createdAt_idx" ON public."FlightBooking" USING btree ("paymentStatus", "createdAt")`
- `CREATE UNIQUE INDEX "FlightBooking_pkey" ON public."FlightBooking" USING btree (id)`
- `CREATE INDEX "FlightBooking_pnr_idx" ON public."FlightBooking" USING btree (pnr)`
- `CREATE INDEX "FlightBooking_providerBookingId_idx" ON public."FlightBooking" USING btree ("providerBookingId")`
- `CREATE UNIQUE INDEX "FlightBooking_userId_idempotencyKey_key" ON public."FlightBooking" USING btree ("userId", "idempotencyKey")`
- `CREATE INDEX "FlightBooking_userId_status_createdAt_idx" ON public."FlightBooking" USING btree ("userId", status, "createdAt")`
- `CREATE INDEX "FlightBooking_visibleToUserIds_idx" ON public."FlightBooking" USING gin ("visibleToUserIds")`

#### public."HotelBookingState"

Columns: id text, userId text, chatSessionId text, hotelId text, providerPropertyId text, optionId text, reviewHash text, correlationId text, tripjackBookingId text, amount integer, currency text, travellers jsonb, contact jsonb, gstin text, paymentOrderId text, razorpayOrderId text, razorpayPaymentId text, razorpayCaptureId text, omsBookingId text, status "HotelBookingStatus", failureReason text, voucherUrl text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, stay jsonb, cancellationCharge integer, refundAmount integer, razorpayRefundId text, cancellationRequestedAt timestamp(3) without time zone, cancelledAt timestamp(3) without time zone, isHold boolean, holdDeadline timestamp(3) without time zone, paymentsPaymentId text, bookRequestedAt timestamp(3) without time zone, gstRegisteredName text, walletAmount integer, details jsonb, cancellationFeeCap integer, cancellationFeeRulesVersion integer, platformFeeCharged integer, pricingRules jsonb

- `CREATE UNIQUE INDEX "HotelBookingState_pkey" ON public."HotelBookingState" USING btree (id)`
- `CREATE INDEX "HotelBookingState_razorpayOrderId_idx" ON public."HotelBookingState" USING btree ("razorpayOrderId")`
- `CREATE INDEX "HotelBookingState_status_updatedAt_idx" ON public."HotelBookingState" USING btree (status, "updatedAt")`
- `CREATE INDEX "HotelBookingState_userId_chatSessionId_idx" ON public."HotelBookingState" USING btree ("userId", "chatSessionId")`
- `CREATE INDEX "HotelBookingState_userId_createdAt_idx" ON public."HotelBookingState" USING btree ("userId", "createdAt")`

#### payments."PaymentOrder"

Columns: id text, razorpayOrderId text, amount integer, currency text, status payments."PaymentOrderStatus", captureMode payments."CaptureMode", referenceType payments."ReferenceType", referenceId text, userId text, receipt text, notes jsonb, authorizedAt timestamp(3) without time zone, capturedAt timestamp(3) without time zone, voidedAt timestamp(3) without time zone, authExpiresAt timestamp(3) without time zone, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, releaseRequestedAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "PaymentOrder_pkey" ON payments."PaymentOrder" USING btree (id)`
- `CREATE UNIQUE INDEX "PaymentOrder_razorpayOrderId_key" ON payments."PaymentOrder" USING btree ("razorpayOrderId")`
- `CREATE INDEX "PaymentOrder_referenceType_referenceId_idx" ON payments."PaymentOrder" USING btree ("referenceType", "referenceId")`
- `CREATE INDEX "PaymentOrder_status_authExpiresAt_idx" ON payments."PaymentOrder" USING btree (status, "authExpiresAt")`
- `CREATE INDEX "PaymentOrder_status_releaseRequestedAt_idx" ON payments."PaymentOrder" USING btree (status, "releaseRequestedAt")`
- `CREATE INDEX "PaymentOrder_userId_idx" ON payments."PaymentOrder" USING btree ("userId")`

#### payments."PaymentTransaction"

Columns: id text, orderId text, razorpayPaymentId text, status payments."TransactionStatus", method text, amount integer, currency text, fee integer, tax integer, cardLast4 text, cardNetwork text, bank text, vpa text, wallet text, errorCode text, errorDescription text, errorSource text, signatureVerified boolean, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "PaymentTransaction_orderId_idx" ON payments."PaymentTransaction" USING btree ("orderId")`
- `CREATE UNIQUE INDEX "PaymentTransaction_pkey" ON payments."PaymentTransaction" USING btree (id)`
- `CREATE UNIQUE INDEX "PaymentTransaction_razorpayPaymentId_key" ON payments."PaymentTransaction" USING btree ("razorpayPaymentId")`
- `CREATE INDEX "PaymentTransaction_status_createdAt_idx" ON payments."PaymentTransaction" USING btree (status, "createdAt")`
- `CREATE INDEX "PaymentTransaction_status_idx" ON payments."PaymentTransaction" USING btree (status)`

#### payments."Refund"

Columns: id text, transactionId text, orderId text, razorpayRefundId text, amount integer, currency text, status payments."RefundStatus", reason payments."RefundReason", initiatedBy text, speed payments."RefundSpeed", notes jsonb, initiatedAt timestamp(3) without time zone, processedAt timestamp(3) without time zone, failedAt timestamp(3) without time zone, failureReason text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "Refund_orderId_idx" ON payments."Refund" USING btree ("orderId")`
- `CREATE UNIQUE INDEX "Refund_pkey" ON payments."Refund" USING btree (id)`
- `CREATE UNIQUE INDEX "Refund_razorpayRefundId_key" ON payments."Refund" USING btree ("razorpayRefundId")`
- `CREATE INDEX "Refund_status_idx" ON payments."Refund" USING btree (status)`
- `CREATE INDEX "Refund_transactionId_idx" ON payments."Refund" USING btree ("transactionId")`

#### public."Wallet"

Columns: id text, userId text, anyBalance integer, currency text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, flightBalance integer, hotelBalance integer

- `CREATE UNIQUE INDEX "Wallet_pkey" ON public."Wallet" USING btree (id)`
- `CREATE UNIQUE INDEX "Wallet_userId_key" ON public."Wallet" USING btree ("userId")`

#### public."WalletEntry"

Columns: id text, walletId text, kind "WalletEntryKind", status "WalletEntryStatus", amount integer, referenceType text, referenceId text, adminUserId text, note text, idempotencyKey text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, bucket "WalletBucket", restrictedAmount integer

- `CREATE UNIQUE INDEX "WalletEntry_held_reference_key" ON public."WalletEntry" USING btree ("referenceType", "referenceId") WHERE (status = 'HELD'::"WalletEntryStatus")`
- `CREATE UNIQUE INDEX "WalletEntry_idempotencyKey_key" ON public."WalletEntry" USING btree ("idempotencyKey")`
- `CREATE UNIQUE INDEX "WalletEntry_pkey" ON public."WalletEntry" USING btree (id)`
- `CREATE INDEX "WalletEntry_referenceType_referenceId_idx" ON public."WalletEntry" USING btree ("referenceType", "referenceId")`
- `CREATE INDEX "WalletEntry_status_updatedAt_idx" ON public."WalletEntry" USING btree (status, "updatedAt")`
- `CREATE INDEX "WalletEntry_walletId_createdAt_idx" ON public."WalletEntry" USING btree ("walletId", "createdAt")`

#### public."SupportTicket"

Columns: id text, number integer, userId text, subject text, priority "SupportTicketPriority", status "SupportTicketStatus", source "SupportTicketSource", userUnread boolean, lastMessageAt timestamp(3) without time zone, closedAt timestamp(3) without time zone, closedByAdminId text, confirmationEmailSentAt timestamp(3) without time zone, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "SupportTicket_number_key" ON public."SupportTicket" USING btree (number)`
- `CREATE UNIQUE INDEX "SupportTicket_pkey" ON public."SupportTicket" USING btree (id)`
- `CREATE INDEX "SupportTicket_status_priority_lastMessageAt_idx" ON public."SupportTicket" USING btree (status, priority, "lastMessageAt")`
- `CREATE INDEX "SupportTicket_userId_lastMessageAt_idx" ON public."SupportTicket" USING btree ("userId", "lastMessageAt")`

#### public."Referral"

Columns: id text, referrerUserId text, refereeUserId text, code text, refereeAmount integer, referrerAmount integer, status "ReferralStatus", rewardedAt timestamp(3) without time zone, rewardReferenceType text, rewardReferenceId text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE UNIQUE INDEX "Referral_pkey" ON public."Referral" USING btree (id)`
- `CREATE UNIQUE INDEX "Referral_refereeUserId_key" ON public."Referral" USING btree ("refereeUserId")`
- `CREATE INDEX "Referral_referrerUserId_createdAt_idx" ON public."Referral" USING btree ("referrerUserId", "createdAt")`
- `CREATE INDEX "Referral_status_createdAt_idx" ON public."Referral" USING btree (status, "createdAt")`

#### public."AnalyticsEvent"

Columns: id text, eventName text, userId text, chatSessionId text, messageId text, intentId text, searchRequestId text, eventAt timestamp(3) without time zone, receivedAt timestamp(3) without time zone, source text, entrypoint text, sessionSequenceNumber integer, properties jsonb, createdAt timestamp(3) without time zone, platform text, appVersion text, clientSessionId text, requestId text

- `CREATE INDEX "AnalyticsEvent_chatSessionId_eventAt_idx" ON public."AnalyticsEvent" USING btree ("chatSessionId", "eventAt")`
- `CREATE INDEX "AnalyticsEvent_eventAt_idx" ON public."AnalyticsEvent" USING btree ("eventAt")`
- `CREATE INDEX "AnalyticsEvent_eventName_eventAt_idx" ON public."AnalyticsEvent" USING btree ("eventName", "eventAt")`
- `CREATE UNIQUE INDEX "AnalyticsEvent_pkey" ON public."AnalyticsEvent" USING btree (id)`
- `CREATE INDEX "AnalyticsEvent_searchRequestId_eventAt_idx" ON public."AnalyticsEvent" USING btree ("searchRequestId", "eventAt")`
- `CREATE INDEX "AnalyticsEvent_userId_eventAt_idx" ON public."AnalyticsEvent" USING btree ("userId", "eventAt")`

#### public."SourceVisit"

Columns: id text, visitorId text, source text, rawSource text, referrerHost text, landingPath text, createdAt timestamp(3) without time zone

- `CREATE INDEX "SourceVisit_createdAt_idx" ON public."SourceVisit" USING btree ("createdAt")`
- `CREATE UNIQUE INDEX "SourceVisit_pkey" ON public."SourceVisit" USING btree (id)`

#### public."AssistantMessageFeedback"

Columns: id text, messageId text, chatSessionId text, userId text, isPositive boolean, comment text, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone

- `CREATE INDEX "AssistantMessageFeedback_chatSessionId_idx" ON public."AssistantMessageFeedback" USING btree ("chatSessionId")`
- `CREATE INDEX "AssistantMessageFeedback_messageId_idx" ON public."AssistantMessageFeedback" USING btree ("messageId")`
- `CREATE UNIQUE INDEX "AssistantMessageFeedback_pkey" ON public."AssistantMessageFeedback" USING btree (id)`
- `CREATE INDEX "AssistantMessageFeedback_userId_idx" ON public."AssistantMessageFeedback" USING btree ("userId")`

#### public."LlmCallLog"

Columns: id text, task text, model text, inputTokens integer, outputTokens integer, totalTokens integer, latencyMs integer, costUsd double precision, success boolean, error text, userId text, chatSessionId text, createdAt timestamp(3) without time zone

- `CREATE INDEX "LlmCallLog_chatSessionId_idx" ON public."LlmCallLog" USING btree ("chatSessionId")`
- `CREATE INDEX "LlmCallLog_createdAt_idx" ON public."LlmCallLog" USING btree ("createdAt")`
- `CREATE UNIQUE INDEX "LlmCallLog_pkey" ON public."LlmCallLog" USING btree (id)`
- `CREATE INDEX "LlmCallLog_task_idx" ON public."LlmCallLog" USING btree (task)`
- `CREATE INDEX "LlmCallLog_userId_idx" ON public."LlmCallLog" USING btree ("userId")`

#### public."UnifiedChatFlowState"

Columns: id text, chatSessionId text, currentFlow "UnifiedFlowType", flightState jsonb, multiCityState jsonb, createdAt timestamp(3) without time zone, updatedAt timestamp(3) without time zone, travelIntent jsonb

- `CREATE UNIQUE INDEX "UnifiedChatFlowState_chatSessionId_key" ON public."UnifiedChatFlowState" USING btree ("chatSessionId")`
- `CREATE INDEX "UnifiedChatFlowState_currentFlow_idx" ON public."UnifiedChatFlowState" USING btree ("currentFlow")`
- `CREATE UNIQUE INDEX "UnifiedChatFlowState_pkey" ON public."UnifiedChatFlowState" USING btree (id)`

#### public."HotelCatalogueSyncRun"

Columns: id text, trigger "HotelCatalogueSyncTrigger", status "HotelCatalogueSyncRunStatus", countries text[], startedByAdminId text, startedAt timestamp(3) without time zone, finishedAt timestamp(3) without time zone, totalHotels integer, indexedCities integer, contentMissingCount integer, version text, error text

- `CREATE UNIQUE INDEX "HotelCatalogueSyncRun_pkey" ON public."HotelCatalogueSyncRun" USING btree (id)`
- `CREATE INDEX "HotelCatalogueSyncRun_startedAt_idx" ON public."HotelCatalogueSyncRun" USING btree ("startedAt")`

## 4. ops objects

| object | exists | privilege |
|---|---|---|
| ops.activity | yes | yes |
| ops.accounts_created(timestamp,timestamp) | yes | yes |
| ops.user_ids_for_emails(text[]) | yes | yes |
| ops.payment_webhooks(timestamp) | yes | yes |

## 5. JSON keys (newest 500 rows each; key names and short type values only)

### FlightBooking.fareSnapshotJson

- top_level: `adultPrice` (238), `cabinClass` (500), `components` (500), `currency` (500), `fareIdentifier` (500), `fareName` (500), `fareOptionId` (500), `isLcc` (238), `miniRule` (500), `source` (500), `totalPrice` (500), `tripInfo` (500)
- tripInfo_type: `array` (500)
- tripInfo_element_keys: `airline` (514), `arrivalTime` (514), `currency` (24), `departureTime` (514), `direction` (514), `flightNumber` (514), `from` (514), `segmentIds` (24), `to` (514), `totalPrice` (24)
- planLeg_type: `missing` (500)
- planLeg_keys: none

### HotelBookingState.stay

- type: `object` (23)
- keys: `checkInDate` (23), `checkOutDate` (23), `hotelName` (23), `imageUrl` (14), `roomName` (23)

### Message.metadata

- top_level: `bookkrInvoked` (189), `card` (171), `cardEdits` (8), `citations` (1), `clientMessageId` (190), `groundingCategory` (1), `hotelCard` (2), `intentConfirmation` (2), `supersededBy` (1), `systemNotice` (4)
- card_type: `flight_results` (91), `intent_confirmation` (53), `flight_flex_strip` (8), `itinerary_options` (7), `payment_result` (5), `itinerary_dates` (4), `flight_date_strip` (2), `hotel_card` (1)
- systemNotice_kind: `flight_prices_viewed` (1), `group_invite_updated` (1), `itinerary_superseded` (1), `member_joined` (1)

## 6. Timing (ms)

connection: 348, excluded_empty: 177, schemas: 170, public."User": 494, public."UserIdentity": 505, public."ChatSession": 571, public."Message": 536, public."ChatSessionMember": 521, public."ChatMembershipPeriod": 468, public."ChatInvite": 551, public."ChatInviteRedemption": 480, public."FlightSearchRequest": 462, public."FlightSearchResult": 466, public."FlightOption": 462, public."HotelSearchRequest": 458, public."HotelSearchResult": 460, public."FlightBooking": 771, public."HotelBookingState": 460, payments."PaymentOrder": 484, payments."PaymentTransaction": 496, payments."Refund": 982, public."Wallet": 794, public."WalletEntry": 2026, public."SupportTicket": 992, public."Referral": 9747, public."AnalyticsEvent": 1050, public."SourceVisit": 1288, public."AssistantMessageFeedback": 572, public."LlmCallLog": 463, public."UnifiedChatFlowState": 792, public."HotelCatalogueSyncRun": 812, ops.activity: 6058, ops.accounts_created(timestamp,timestamp): 7993, ops.user_ids_for_emails(text[]): 8806, ops.payment_webhooks(timestamp): 896, FlightBooking.fareSnapshotJson: 5412, HotelBookingState.stay: 272, Message.metadata: 8688

## Result

- public."FlightOption": column searchRequestId missing
