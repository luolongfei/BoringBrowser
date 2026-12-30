// SPDX-License-Identifier: GPL-3.0-only
#include "socks5_auth.h"

#include <cassert>
#include <string>

using Auth = boringbrowser::Socks5Auth;
using Result = Auth::Result;
using namespace std::string_view_literals;

int main() {
  constexpr auto method = "\x05\x02"sv;
  constexpr auto success = "\x01\x00"sv;
  static_assert(Auth::kGreeting == "\x05\x01\x02"sv);

  Auth auth;
  assert(!auth.authenticated() && auth.request().empty());
  assert(auth.BuildRequest(method, "u", "p") == Result::kOk);
  assert(auth.request() == "\x01\x01u\x01p"sv);
  assert(!auth.authenticated());
  assert(auth.AcceptReply(success) == Result::kOk);
  assert(auth.authenticated() && auth.request().empty());
  assert(auth.AcceptReply(success) == Result::kInvalidSequence);
  assert(!auth.authenticated());

  const std::string full(255, 'x');
  Auth maximum;
  assert(maximum.BuildRequest(method, full, full) == Result::kOk);
  assert(maximum.request() == "\x01\xff" + full + "\xff" + full);
  assert(maximum.request().size() == 513);
  Auth utf8;
  assert(utf8.BuildRequest(method, u8"测", u8"试") == Result::kOk);
  assert(utf8.request() == u8"\x01\x03测\x03试"sv);

  for (const auto& invalid : {std::string(), std::string(256, 'x')}) {
    Auth bad_user, bad_password;
    assert(bad_user.BuildRequest(method, invalid, "p") == Result::kInvalidUsername);
    assert(bad_password.BuildRequest(method, "u", invalid) == Result::kInvalidPassword);
    assert(bad_user.request().empty() && bad_password.request().empty());
  }
  for (int code = 0; code <= 255; ++code) {
    if (code != 2) {
      Auth rejected;
      const char frame[] = {5, static_cast<char>(code)};
      assert(rejected.BuildRequest({frame, 2}, "u", "p") == Result::kMethodRejected);
      assert(rejected.request().empty());
      assert(rejected.BuildRequest(method, "u", "p") == Result::kInvalidSequence);
    }
    if (code != 0) {
      Auth denied;
      const char frame[] = {1, static_cast<char>(code)};
      assert(denied.BuildRequest(method, "u", "p") == Result::kOk);
      assert(denied.AcceptReply({frame, 2}) == Result::kAuthenticationFailed);
      assert(denied.request().empty() && !denied.authenticated());
      assert(denied.AcceptReply(success) == Result::kInvalidSequence);
    }
  }
  for (auto invalid : {""sv, "\x05"sv, "\x03\x02"sv, "\x05\x02\x00"sv}) {
    Auth hello, reply;
    assert(hello.BuildRequest(invalid, "u", "p") == Result::kMalformedReply);
    assert(reply.BuildRequest(method, "u", "p") == Result::kOk);
    assert(reply.AcceptReply(invalid) == Result::kMalformedReply);
    assert(reply.request().empty() && !reply.authenticated());
  }
  Auth premature, duplicate;
  assert(premature.AcceptReply(success) == Result::kInvalidSequence);
  assert(duplicate.BuildRequest(method, "u", "p") == Result::kOk);
  assert(duplicate.BuildRequest(method, "u", "p") == Result::kInvalidSequence);
  assert(duplicate.request().empty());
}
