import {test,expect} from "bun:test"
import {formatElapsed} from "./elapsed"
test("elapsed display uses absolute timestamps, clamps clock skew, and supports hours",()=>{
 expect(formatElapsed(1000,62000)).toBe("01:01")
 expect(formatElapsed(1000,3662000)).toBe("1:01:01")
 expect(formatElapsed(1000,0)).toBe("00:00")
})
