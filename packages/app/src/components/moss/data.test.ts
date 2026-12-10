import {expect,test} from 'bun:test'
import {fmtTokens,fmtCost,fmtTimer} from './data'
test('unknown measurements are not invented zero values',()=>{
 expect(fmtTokens(undefined)).toBe('—');expect(fmtCost(undefined)).toBe('—');expect(fmtTimer(undefined)).toBe('—')
 expect(fmtTokens(0)).toBe('0');expect(fmtCost(0)).toBe('$0.00');expect(fmtTimer(0)).toBe('0s')
})
