import {expect,test} from 'bun:test'
import {questionAnswers} from './question-answers'
const options=[{label:'A',description:'First'},{label:'B',description:'Second'}]
test('custom-only question is unanswered until real text exists',()=>{
 const questions=[{header:'Answer',question:'What?',options:[]}]
 expect(questionAnswers(questions,{},{})).toEqual([[]])
 expect(questionAnswers(questions,{}, {0:'  actual text  '})).toEqual([['actual text']])
})
test('multiple choices and custom answers preserve selections and reject stale choices',()=>{
 expect(questionAnswers([{header:'Answer',question:'Which?',multiple:true,options}],{0:['A','B','old']},{0:'C'})).toEqual([['A','B','C']])
 expect(questionAnswers([{header:'Answer',question:'Which?',custom:false,options}],{0:['A']},{0:'C'})).toEqual([['A']])
})
test('single-choice questions reject extra selections and custom text replaces the choice',()=>{
 expect(questionAnswers([{header:'Answer',question:'Which?',multiple:false,options}],{0:['A','B']},{})).toEqual([['A']])
 expect(questionAnswers([{header:'Answer',question:'Which?',multiple:false,options}],{0:['A']},{0:'Custom'})).toEqual([['Custom']])
})
