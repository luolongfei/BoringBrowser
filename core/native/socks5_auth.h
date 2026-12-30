// SPDX-License-Identifier: GPL-3.0-only
#ifndef BORINGBROWSER_CORE_NATIVE_SOCKS5_AUTH_H_
#define BORINGBROWSER_CORE_NATIVE_SOCKS5_AUTH_H_

#include <array>
#include <cstddef>
#include <string_view>

namespace boringbrowser {

// One handshake per upstream TCP connection. The caller owns the socket.
class Socks5Auth final {
 public:
  enum class Result {
    kOk,
    kInvalidSequence,
    kMalformedReply,
    kMethodRejected,
    kInvalidUsername,
    kInvalidPassword,
    kAuthenticationFailed,
  };

  // RFC 1928: advertise only username/password authentication.
  static constexpr std::string_view kGreeting{"\x05\x01\x02", 3};

  Socks5Auth() = default;
  Socks5Auth(const Socks5Auth&) = delete;
  Socks5Auth& operator=(const Socks5Auth&) = delete;
  ~Socks5Auth();

  // Both replies must be complete two-byte frames. Close on any failure.
  [[nodiscard]] Result BuildRequest(std::string_view method_reply,
                                    std::string_view username,
                                    std::string_view password);
  // Valid until the next non-const call or destruction.
  [[nodiscard]] std::string_view request() const {
    return {packet_.data(), length_};
  }
  [[nodiscard]] Result AcceptReply(std::string_view reply);
  [[nodiscard]] bool authenticated() const { return state_ == State::kDone; }

 private:
  enum class State { kMethod, kReply, kDone, kFailed };
  void Clear();
  State state_ = State::kMethod;
  std::array<char, 3 + 2 * 255> packet_{};
  std::size_t length_ = 0;
};

}  // namespace boringbrowser
#endif  // BORINGBROWSER_CORE_NATIVE_SOCKS5_AUTH_H_
