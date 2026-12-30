// SPDX-License-Identifier: GPL-3.0-only
#include "socks5_auth.h"

#include <cstring>

namespace boringbrowser {

Socks5Auth::~Socks5Auth() {
  Clear();
}

void Socks5Auth::Clear() {
  volatile char* data = packet_.data();
  while (length_ != 0)
    data[--length_] = 0;
}

Socks5Auth::Result Socks5Auth::BuildRequest(std::string_view method_reply,
                                           std::string_view username,
                                           std::string_view password) {
  const State previous = state_;
  state_ = State::kFailed;
  Clear();
  if (previous != State::kMethod)
    return Result::kInvalidSequence;
  if (method_reply.size() != 2 || method_reply[0] != 5)
    return Result::kMalformedReply;
  if (method_reply[1] != 2)
    return Result::kMethodRejected;
  if (username.empty() || username.size() > 255)
    return Result::kInvalidUsername;
  if (password.empty() || password.size() > 255)
    return Result::kInvalidPassword;

  packet_[length_++] = 1;  // RFC 1929 subnegotiation version.
  for (const auto field : {username, password}) {
    packet_[length_++] = static_cast<char>(field.size());
    std::memcpy(packet_.data() + length_, field.data(), field.size());
    length_ += field.size();
  }
  state_ = State::kReply;
  return Result::kOk;
}

Socks5Auth::Result Socks5Auth::AcceptReply(std::string_view reply) {
  const State previous = state_;
  state_ = State::kFailed;
  Clear();
  if (previous != State::kReply)
    return Result::kInvalidSequence;
  if (reply.size() != 2 || reply[0] != 1)
    return Result::kMalformedReply;
  if (reply[1] != 0)
    return Result::kAuthenticationFailed;
  state_ = State::kDone;
  return Result::kOk;
}

}  // namespace boringbrowser
